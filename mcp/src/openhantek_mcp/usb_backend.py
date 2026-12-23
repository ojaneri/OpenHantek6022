"""Direct USB backend for the 6022BE/BL (no sigrok in the loop).

Protocol grounded in the upstream source (hantekprotocol/controlcode.h,
models/modelDSO6022.cpp, usb/ezusb.cpp) and Ho-Ro/Hantek6022API:
vendor control writes 0xE0/0xE1 gain (1/2/5/10), 0xE2 sample-rate code,
0xE3 start/stop sampling, 0xE4 channel count, 0xE5 coupling (HW mod),
0xE6 cal-output frequency code, 0xA0 EZ-USB firmware upload to RAM,
0xA2 EEPROM; samples stream interleaved CH1/CH2 on bulk endpoint 0x86.

The transport is injectable: tests drive a FakeTransport, real use goes
through libusb1 (``pip install openhantek-mcp[usb]``; on Windows also
libusb-1.0.dll + WinUSB/Zadig for 04B4:602A and 04B5:602A).

NOT yet validated on real hardware -- see README. Firmware is loaded
from the OpenHantek6022 tree (openhantek/res/firmware/*.hex) or
$OPENHANTEK_MCP_FIRMWARE; it lives in RAM only and cannot brick the scope.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from .calibration import HW_GAIN, Calibration
from .config import ScopeConfig

# effective sample rate -> (firmware rate code, downsampling), modelDSO6022.cpp
RATE_CODES = {
    100: (102, 200), 200: (104, 200), 500: (110, 200), 1_000: (120, 200),
    2_000: (140, 200), 5_000: (1, 200), 10_000: (1, 100), 20_000: (2, 100),
    50_000: (5, 100), 100_000: (10, 100), 200_000: (10, 50),
    500_000: (10, 20), 1_000_000: (10, 10), 2_000_000: (10, 5),
    5_000_000: (10, 2), 10_000_000: (10, 1), 12_000_000: (12, 1),
    15_000_000: (15, 1), 24_000_000: (24, 1), 30_000_000: (30, 1),
}
CAL_FREQ_STEPS = [32, 40, 50, 60, 80, 100, 120, 160, 200, 250, 300, 400, 440,
                  500, 600, 660, 800, 1000, 1200, 1600, 2000, 2500, 3000,
                  4000, 5000, 6000, 8000, 10_000, 12_000, 16_000, 20_000,
                  25_000, 30_000, 40_000, 50_000, 60_000, 80_000, 100_000]


def cal_freq_code(hz: float) -> int:
    """0xE6 value for a cal-output frequency (controlcode.h encoding)."""
    hz = min(CAL_FREQ_STEPS, key=lambda s: abs(s - hz))
    if hz == 32:
        return 103
    if hz < 1000:
        return 100 + hz // 10
    return hz // 1000  # 1..100 -> kHz; 100 Hz step value 0 also exists


def parse_intel_hex(text: str) -> list[tuple[int, bytes]]:
    """Intel HEX -> [(address, data)] segments (data records only)."""
    segments, base = [], 0
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(":") or len(line) < 11:
            continue
        raw = bytes.fromhex(line[1:])
        count, addr, rectype = raw[0], (raw[1] << 8) | raw[2], raw[3]
        data = raw[4:4 + count]
        if rectype == 0x00:
            segments.append((base + addr, data))
        elif rectype == 0x04:
            base = ((data[0] << 8) | data[1]) << 16
        elif rectype == 0x02:
            base = ((data[0] << 8) | data[1]) << 4
    return segments


class UsbError(RuntimeError):
    pass


class FakeTransport:
    """In-memory transport for tests: records control writes, serves a
    synthetic interleaved ADC stream (sine on CH1, square on CH2)."""

    def __init__(self, firmware_present: bool = True):
        self.firmware_present = firmware_present
        self.writes: list[tuple[int, int, bytes]] = []
        self.eeprom_writes: list[tuple[int, bytes]] = []
        self._pos = 0

    def control_write(self, request: int, value: int, data: bytes = b"") -> None:
        self.writes.append((request, value, bytes(data)))

    def control_read(self, request: int, value: int, length: int) -> bytes:
        return bytes([0x80] * length)  # neutral EEPROM calibration

    def bulk_read(self, endpoint: int, length: int) -> bytes:
        n = length // 2
        i = np.arange(self._pos, self._pos + n)
        self._pos += n
        ch1 = np.clip(128 + 60 * np.sin(2 * np.pi * i / 1000), 0, 255)
        ch2 = np.where(np.sin(2 * np.pi * i / 1000) >= 0, 180, 76)
        out = np.empty(2 * n, dtype=np.uint8)
        out[0::2], out[1::2] = ch1.astype(np.uint8), ch2.astype(np.uint8)
        return out.tobytes()

    def upload_firmware(self, segments) -> None:
        self.firmware_present = True
        self.writes.append((0xA0, len(segments), b""))

    def write_eeprom(self, offset: int, data: bytes) -> None:
        self.eeprom_writes.append((offset, bytes(data)))


class LibUsbTransport:
    """Real transport via libusb1. Raises UsbError with guidance when the
    library, DLL, driver or device is missing."""

    IDS = [(0x04B5, 0x602A), (0x04B4, 0x602A), (0x04B5, 0x6022), (0x04B4, 0x6022)]

    def __init__(self):
        try:
            import usb1
        except ImportError as exc:
            raise UsbError(
                "libusb1 not installed: pip install 'openhantek-mcp[usb]' "
                "(Windows also needs libusb-1.0.dll on PATH and WinUSB via "
                "Zadig for 04B4:602A + 04B5:602A)") from exc
        self._usb1 = usb1
        self.ctx = usb1.USBContext()
        self.handle = None
        self.firmware_present = False
        for vid, pid in self.IDS:
            handle = self.ctx.openByVendorIDAndProductID(vid, pid)
            if handle is not None:
                self.handle = handle
                self.firmware_present = vid == 0x04B5
                break
        if self.handle is None:
            raise UsbError(
                "no 6022BE/BL found on USB (H position of the H/P switch? "
                "WinUSB driver installed via Zadig for both IDs?)")
        try:
            self.handle.claimInterface(0)
        except Exception:
            pass  # may already be claimed / not needed on Windows

    def control_write(self, request: int, value: int, data: bytes = b"") -> None:
        # 0xEx requests: wValue=0, payload byte(s) in data (controlcode.h);
        # EZ-USB internal writes use wValue=address.
        wvalue = value if request == 0xA0 else 0
        self.handle.controlWrite(0x40, request, wvalue, 0, data, timeout=1000)

    def control_read(self, request: int, value: int, length: int) -> bytes:
        return bytes(self.handle.controlRead(0xC0, request, value, 0, length,
                                             timeout=1000))

    def bulk_read(self, endpoint: int, length: int) -> bytes:
        return bytes(self.handle.bulkRead(endpoint, length, timeout=5000))

    def upload_firmware(self, segments) -> None:
        # Hold CPU in reset (CPUCS 0xE600 = 1), write RAM, release (= 0).
        self.control_write(0xA0, 0xE600, b"\x01")
        for addr, data in segments:
            for off in range(0, len(data), 512):
                chunk = data[off:off + 512]
                self.handle.controlWrite(0x40, 0xA0, addr + off, 0, chunk,
                                         timeout=1000)
        self.control_write(0xA0, 0xE600, b"\x00")
        self.firmware_present = True

    def write_eeprom(self, offset: int, data: bytes) -> None:
        self.handle.controlWrite(0x40, 0xA2, offset, 0, data, timeout=1000)


def find_firmware() -> Path | None:
    env = os.environ.get("OPENHANTEK_MCP_FIRMWARE")
    if env and Path(env).exists():
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        for name in ("dso6022bl-firmware.hex", "dso6022be-firmware.hex"):
            candidate = parent / "openhantek" / "res" / "firmware" / name
            if candidate.exists():
                return candidate
    return None


class UsbScopeBackend:
    def __init__(self, transport=None, calibration: Calibration | None = None):
        self.transport = transport if transport is not None else LibUsbTransport()
        self.calibration = calibration or Calibration()

    def connect(self) -> dict:
        if not getattr(self.transport, "firmware_present", False):
            fw = find_firmware()
            if fw is None:
                raise UsbError(
                    "scope has no firmware loaded and no firmware .hex found; "
                    "set OPENHANTEK_MCP_FIRMWARE to dso6022bl-firmware.hex "
                    "from the OpenHantek6022 tree")
            self.transport.upload_firmware(parse_intel_hex(fw.read_text()))
            return {"firmware_uploaded": str(fw),
                    "note": "device re-enumerates as 04B5:602A; reconnect if "
                            "the handle went stale"}
        return {"firmware_uploaded": None}

    def apply_config(self, cfg: ScopeConfig) -> None:
        t = self.transport
        t.control_write(0xE0, 0, bytes([HW_GAIN[int(cfg.ch1.volts_per_div * 1000)]]))
        t.control_write(0xE1, 0, bytes([HW_GAIN[int(cfg.ch2.volts_per_div * 1000)]]))
        code, _ = RATE_CODES[cfg.sample_rate]
        t.control_write(0xE2, 0, bytes([code]))
        t.control_write(0xE4, 0, bytes([2 if cfg.ch2.enabled else 1]))
        coupling = (1 if cfg.ch1.coupling == "ac" else 0) | \
                   (2 if cfg.ch2.coupling == "ac" else 0)
        t.control_write(0xE5, 0, bytes([coupling]))
        t.control_write(0xE6, 0, bytes([cal_freq_code(cfg.cal_output_hz)]))

    def set_cal_frequency(self, hz: float) -> None:
        self.transport.control_write(0xE6, 0, bytes([cal_freq_code(hz)]))

    def capture(self, cfg: ScopeConfig) -> tuple[dict, dict]:
        self.apply_config(cfg)
        _, downsample = RATE_CODES[cfg.sample_rate]
        channels = 2 if cfg.ch2.enabled else 1
        # drop the start transient, like upstream (2K+480 samples)
        skip = 2528
        want = (cfg.record_length * downsample + skip) * channels
        self.transport.control_write(0xE3, 0, b"\x00")  # start sampling
        try:
            raw = b""
            while len(raw) < want:
                chunk = self.transport.bulk_read(0x86, min(65536, want - len(raw)))
                if not chunk:
                    break
                raw += chunk
        finally:
            self.transport.control_write(0xE3, 0, b"\x01")  # stop sampling
        counts = np.frombuffer(raw[:want], dtype=np.uint8).astype(float)
        counts = counts[skip * channels:]
        data: dict[str, np.ndarray] = {}
        for ch, name in ((0, "ch1"), (1, "ch2")):
            if ch >= channels:
                continue
            col = counts[ch::channels]
            if downsample > 1:
                usable = len(col) // downsample * downsample
                col = col[:usable].reshape(-1, downsample).mean(axis=1)
            col = col[:cfg.record_length]
            ch_cfg = getattr(cfg, name)
            data[f"{name}_v"] = self.calibration.counts_to_volts(
                col, ch, int(ch_cfg.volts_per_div * 1000),
                probe_attenuation=ch_cfg.probe_attenuation)
        n = min(len(v) for v in data.values())
        data = {k: v[:n] for k, v in data.items()}
        data["time_s"] = np.arange(n) / cfg.sample_rate
        return data, {"triggered": None, "source": "usb direct (unvalidated on HW)",
                      "calibration": self.calibration.source}

    def write_eeprom_calibration(self, data: bytes) -> None:
        self.transport.write_eeprom(8, data)
