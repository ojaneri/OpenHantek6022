"""Pure-Python protocol decoders over logic captures.

UART, SPI, I2C, CAN (classic, destuffed) and 1-Wire, implemented directly
on sampled 0/1 arrays so they are testable with synthetic signals and do
not depend on libsigrokdecode being installed. Each decoder returns a
list of transaction dicts with start/end times in seconds.
"""
from __future__ import annotations

import numpy as np


def _edges(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    v = np.asarray(v).astype(int)
    idx = np.where(np.diff(v) != 0)[0] + 1
    return idx, v[idx]  # index of first sample at new level, new level


def _sample_at(t: np.ndarray, v: np.ndarray, when: float) -> int:
    i = int(np.searchsorted(t, when))
    return int(v[min(max(i, 0), len(v) - 1)])


def decode_uart(t, v, baud: float = 115200, parity: str = "none",
                stop_bits: float = 1.0, invert: bool = False) -> list[dict]:
    """8N1-style UART. Idle high (unless invert). Returns byte transactions."""
    t = np.asarray(t, float); v = np.asarray(v).astype(int)
    if invert:
        v = 1 - v
    bit = 1.0 / baud
    out, i = [], 0
    idx, levels = _edges(v)
    starts = idx[levels == 0]
    used_until = -1.0
    for s in starts:
        t0 = t[s]
        if t0 < used_until:
            continue
        # confirm start bit at its center
        if _sample_at(t, v, t0 + 0.5 * bit) != 0:
            continue
        bits = [_sample_at(t, v, t0 + (1.5 + k) * bit) for k in range(8)]
        byte = sum(b << k for k, b in enumerate(bits))
        pos = 9.5
        parity_ok = None
        if parity in ("even", "odd"):
            pbit = _sample_at(t, v, t0 + pos * bit)
            ones = bin(byte).count("1") + pbit
            parity_ok = (ones % 2 == 0) if parity == "even" else (ones % 2 == 1)
            pos += 1
        stop_ok = _sample_at(t, v, t0 + pos * bit) == 1
        end = t0 + (pos + stop_bits - 0.5) * bit
        out.append({"type": "uart_byte", "start_s": float(t0), "end_s": float(end),
                    "value": byte, "hex": f"0x{byte:02X}",
                    "ascii": chr(byte) if 32 <= byte < 127 else None,
                    "parity_ok": parity_ok, "framing_ok": bool(stop_ok)})
        used_until = end
    return out


def decode_spi(t, clk, mosi=None, miso=None, cs=None, mode: int = 0,
               bit_order: str = "msb", word_bits: int = 8) -> list[dict]:
    """SPI words sampled on the active clock edge (CPOL/CPHA from mode)."""
    t = np.asarray(t, float)
    clk = np.asarray(clk).astype(int)
    cpol, cpha = (mode >> 1) & 1, mode & 1
    # sample on leading edge if CPHA=0, trailing if CPHA=1
    sample_level = (1 - cpol) if cpha == 0 else cpol
    idx, levels = _edges(clk)
    sample_idx = idx[levels == sample_level]
    cs_arr = np.asarray(cs).astype(int) if cs is not None else None
    out, mosi_bits, miso_bits, word_start = [], [], [], None

    def flush(end_t):
        nonlocal mosi_bits, miso_bits, word_start
        if len(mosi_bits) == word_bits or len(miso_bits) == word_bits:
            def val(bits):
                if not bits:
                    return None
                if bit_order == "lsb":
                    return sum(b << k for k, b in enumerate(bits))
                return int("".join(map(str, bits)), 2)
            out.append({"type": "spi_word", "start_s": float(word_start),
                        "end_s": float(end_t), "mosi": val(mosi_bits),
                        "miso": val(miso_bits)})
        mosi_bits, miso_bits, word_start = [], [], None

    for i in sample_idx:
        if cs_arr is not None and cs_arr[i] != 0:
            flush(t[i])
            continue
        if word_start is None:
            word_start = t[i]
        if mosi is not None:
            mosi_bits.append(int(np.asarray(mosi)[i]))
        if miso is not None:
            miso_bits.append(int(np.asarray(miso)[i]))
        if max(len(mosi_bits), len(miso_bits)) >= word_bits:
            flush(t[i])
    flush(t[-1] if len(t) else 0.0)
    return out


def decode_i2c(t, scl, sda) -> list[dict]:
    """I2C transactions: address, R/W, data bytes, ACK/NACK, start/stop."""
    t = np.asarray(t, float)
    scl = np.asarray(scl).astype(int); sda = np.asarray(sda).astype(int)
    out, cur, bits, ack_pending = [], None, [], False
    for i in range(1, len(t)):
        # START: SDA falls while SCL high; STOP: SDA rises while SCL high
        if scl[i] == 1 and scl[i - 1] == 1 and sda[i - 1] == 1 and sda[i] == 0:
            if cur is not None:
                cur["repeated_start"] = True
                out.append(cur)
            cur = {"type": "i2c", "start_s": float(t[i]), "address": None,
                   "read": None, "data": [], "acks": []}
            bits, ack_pending = [], False
            continue
        if scl[i] == 1 and scl[i - 1] == 1 and sda[i - 1] == 0 and sda[i] == 1:
            if cur is not None:
                cur["end_s"] = float(t[i])
                out.append(cur)
                cur = None
            continue
        if cur is not None and scl[i - 1] == 0 and scl[i] == 1:
            if ack_pending:
                cur["acks"].append(sda[i] == 0)
                ack_pending = False
                bits = []
            else:
                bits.append(int(sda[i]))
                if len(bits) == 8:
                    byte = int("".join(map(str, bits)), 2)
                    if cur["address"] is None:
                        cur["address"] = byte >> 1
                        cur["read"] = bool(byte & 1)
                    else:
                        cur["data"].append(byte)
                    ack_pending = True
    if cur is not None:
        cur["end_s"] = float(t[-1])
        cur["incomplete"] = True
        out.append(cur)
    return out


def decode_onewire(t, v) -> list[dict]:
    """1-Wire: reset/presence pulses and LSB-first bytes."""
    t = np.asarray(t, float); v = np.asarray(v).astype(int)
    idx, levels = _edges(v)
    out, bits, byte_start = [], [], None
    # pulse widths: low duration of each pulse
    pulses = []
    for k, i in enumerate(idx):
        if levels[k] == 0:
            j = idx[k + 1] if k + 1 < len(idx) else len(t) - 1
            pulses.append((t[i], t[j] - t[i]))
    for start, width in pulses:
        if width >= 400e-6:
            if bits:
                bits = []
            out.append({"type": "onewire_reset", "start_s": float(start),
                        "end_s": float(start + width), "width_us": width * 1e6})
            continue
        if 60e-6 <= width <= 240e-6 and out and out[-1]["type"] == "onewire_reset" \
                and start - out[-1]["end_s"] < 100e-6:
            out.append({"type": "onewire_presence", "start_s": float(start),
                        "end_s": float(start + width), "width_us": width * 1e6})
            continue
        if not bits:
            byte_start = start
        bits.append(1 if width < 30e-6 else 0)  # short low = 1, long low = 0
        if len(bits) == 8:
            byte = sum(b << k for k, b in enumerate(bits))
            out.append({"type": "onewire_byte", "start_s": float(byte_start),
                        "end_s": float(start + width), "value": byte,
                        "hex": f"0x{byte:02X}"})
            bits = []
    return out


def decode_can(t, v, baud: float = 500_000) -> list[dict]:
    """Classic CAN data frames (11-bit ID) from a dominant=0/recessive=1
    sampled line (e.g. CAN RX pin). Destuffs and parses ID/DLC/data;
    CRC is reported but not verified against a computed value here."""
    t = np.asarray(t, float); v = np.asarray(v).astype(int)
    bit = 1.0 / baud
    idx, levels = _edges(v)
    out, used_until = [], -1.0
    for s in idx[levels == 0]:  # SOF falling edge
        t0 = t[s]
        if t0 < used_until:
            continue
        # sample raw bits until EOF (7 recessive) or a hard cap
        raw, pos, recessive_run = [], 0, 0
        while pos < 200:
            b = _sample_at(t, v, t0 + (pos + 0.5) * bit)
            raw.append(b)
            recessive_run = recessive_run + 1 if b == 1 else 0
            pos += 1
            if pos > 20 and recessive_run >= 10:
                break
        # destuff: after 5 equal bits in SOF..CRC field, drop the next bit
        bits, run, last = [], 0, None
        for b in raw:
            if run == 5:
                run, last = 0, None
                continue  # stuff bit
            bits.append(b)
            run = run + 1 if b == last else 1
            last = b
            if len(bits) >= 19:
                dlc = int("".join(map(str, bits[15:19])), 2)
                if len(bits) >= 19 + 8 * min(dlc, 8) + 15:
                    break
        if len(bits) < 19 or bits[0] != 0:
            continue
        can_id = int("".join(map(str, bits[1:12])), 2)
        rtr, ide = bits[12], bits[13]
        if ide:
            continue  # extended frames not parsed in this decoder
        dlc = int("".join(map(str, bits[15:19])), 2)
        nbytes = min(dlc, 8)
        data = []
        for k in range(nbytes):
            chunk = bits[19 + 8 * k:19 + 8 * (k + 1)]
            if len(chunk) == 8:
                data.append(int("".join(map(str, chunk)), 2))
        end = t0 + pos * bit
        out.append({"type": "can_frame", "start_s": float(t0), "end_s": float(end),
                    "id": can_id, "id_hex": f"0x{can_id:03X}", "rtr": bool(rtr),
                    "dlc": dlc, "data": data})
        used_until = end
    return out


DECODERS = ("uart", "spi", "i2c", "can", "onewire")


def decode(protocol: str, t, channels: dict[int, np.ndarray],
           mapping: dict[str, int], params: dict | None = None) -> list[dict]:
    """Dispatch by protocol name. `mapping` maps signal role -> channel no.,
    e.g. uart {"tx":0}, spi {"clk":0,"mosi":1,"miso":2,"cs":3},
    i2c {"scl":0,"sda":1}, can {"rx":0}, onewire {"dq":0}."""
    params = params or {}

    def ch(role, required=True):
        if role not in mapping:
            if required:
                raise ValueError(f"decode {protocol}: mapping needs {role!r}")
            return None
        n = int(mapping[role])
        if n not in channels:
            raise ValueError(f"decode {protocol}: channel D{n} not in capture "
                             f"(have {sorted(channels)})")
        return channels[n]

    if protocol == "uart":
        return decode_uart(t, ch("tx"), **params)
    if protocol == "spi":
        return decode_spi(t, ch("clk"), ch("mosi", False), ch("miso", False),
                          ch("cs", False), **params)
    if protocol == "i2c":
        return decode_i2c(t, ch("scl"), ch("sda"))
    if protocol == "can":
        return decode_can(t, ch("rx"), **params)
    if protocol == "onewire":
        return decode_onewire(t, ch("dq"))
    raise ValueError(f"unknown protocol {protocol!r}; use one of {DECODERS}")
