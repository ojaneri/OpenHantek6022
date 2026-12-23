"""Device manager: acquisition state machine + capture storage.

Backends
--------
simulator : deterministic synthetic signals (default; CI/dry-run safe)
sigrok    : logic analyzer (and scope) through a local ``sigrok-cli``
            (fx2lafw for the 6022BL in P position, hantek-6xxx in H position)
hantek6022: direct USB scope backend (libusb, open firmware;
            not yet validated on real hardware, see README)

The manager owns start/stop/single semantics so every backend behaves the
same from the agent's point of view.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from . import doctor as doctor_mod
from . import measurements as meas
from . import render, simulator
from . import decoders as decoders_mod
from .calibration import Calibration, find_ini, load_ini, write_ini
from .profiles import ProfileStore
from .sigrok_io import parse_sigrok_csv, scope_args
from .vcd import write_vcd
from .config import LogicConfig, ScopeConfig

BACKENDS = ("simulator", "sigrok", "hantek6022")


class DeviceError(RuntimeError):
    pass


class DeviceManager:
    def __init__(self, backend: str = "simulator", capture_dir: str | Path = "captures",
                 sigrok_cli: str = "sigrok-cli", usb_transport=None):
        if backend not in BACKENDS:
            raise DeviceError(f"backend must be one of {BACKENDS}")
        self.backend = backend
        self.capture_dir = Path(capture_dir)
        self.sigrok_cli = sigrok_cli
        self.scope = ScopeConfig()
        self.logic = LogicConfig()
        self.state = "stopped"  # stopped | running | single_armed | triggered
        self.connected = backend == "simulator"
        self.last_capture: dict | None = None
        self._lock = threading.Lock()
        self._phase = 0.0
        self._usb_transport = usb_transport
        self._usb = None
        self.calibration = Calibration()
        self.theme = os.environ.get("OPENHANTEK_MCP_THEME", render.DEFAULT_THEME)
        render.get_theme(self.theme)  # validate early

    # -- device ---------------------------------------------------------
    def status(self) -> dict:
        return {
            "backend": self.backend,
            "connected": self.connected,
            "state": self.state,
            "device": "Hantek 6022BL (simulated)" if self.backend == "simulator"
                      else "Hantek 6022BL",
            "sigrok_cli": shutil.which(self.sigrok_cli),
            "capture_dir": str(self.capture_dir.resolve()),
            "last_capture": (self.last_capture or {}).get("id"),
            "theme": self.theme,
        }

    def connect(self, backend: str | None = None) -> dict:
        if backend:
            if backend not in BACKENDS:
                raise DeviceError(f"backend must be one of {BACKENDS}")
            self.backend = backend
        if self.backend == "sigrok" and not shutil.which(self.sigrok_cli):
            raise DeviceError(
                "sigrok-cli not found on PATH. Install sigrok (Windows: sigrok-cli "
                "installer from sigrok.org) or set OPENHANTEK_MCP_SIGROK_CLI.")
        if self.backend == "hantek6022":
            from .usb_backend import UsbError, UsbScopeBackend
            try:
                self._usb = UsbScopeBackend(transport=self._usb_transport,
                                            calibration=self.calibration)
                info = self._usb.connect()
            except UsbError as exc:
                raise DeviceError(str(exc)) from exc
            self.connected = True
            return {**self.status(), **info}
        self.connected = True
        return self.status()

    def disconnect(self) -> dict:
        self.state = "stopped"
        self.connected = self.backend == "simulator"
        return self.status()

    # -- configuration --------------------------------------------------
    def get_config(self) -> dict:
        return {"scope": self.scope.to_dict(), "logic": self.logic.to_dict(),
                "state": self.state, "backend": self.backend}

    def set_scope(self, **kw) -> dict:
        with self._lock:
            cfg = ScopeConfig(**{**self._scope_kwargs(), **kw})
            cfg.validate()
            self.scope = cfg
        return self.get_config()

    def _scope_kwargs(self) -> dict:
        from dataclasses import asdict
        d = asdict(self.scope)
        from .config import ChannelConfig, TriggerConfig
        d["ch1"] = ChannelConfig(**d["ch1"])
        d["ch2"] = ChannelConfig(**d["ch2"])
        d["trigger"] = TriggerConfig(**d["trigger"])
        return d

    def set_channel(self, channel: str, **kw) -> dict:
        if channel not in ("ch1", "ch2"):
            raise DeviceError("channel must be ch1 or ch2")
        from dataclasses import replace
        with self._lock:
            new = replace(getattr(self.scope, channel), **kw)
            cfg = ScopeConfig(**{**self._scope_kwargs(), channel: new})
            cfg.validate()
            self.scope = cfg
        return self.get_config()

    def set_trigger(self, **kw) -> dict:
        from dataclasses import replace
        with self._lock:
            cfg = ScopeConfig(**{**self._scope_kwargs(),
                                 "trigger": replace(self.scope.trigger, **kw)})
            cfg.validate()
            self.scope = cfg
        return self.get_config()

    def set_logic(self, **kw) -> dict:
        from dataclasses import replace
        with self._lock:
            cfg = replace(self.logic, **kw)
            cfg.validate()
            self.logic = cfg
        return self.get_config()

    # -- acquisition ----------------------------------------------------
    def start(self) -> dict:
        self._require_connected()
        self.state = "running"
        return self.status()

    def stop(self) -> dict:
        self.state = "stopped"
        return self.status()

    def single(self) -> dict:
        """Arm a single acquisition and capture one triggered record."""
        self._require_connected()
        self.state = "single_armed"
        result = self.capture(kind="scope")
        self.state = "stopped"
        return result

    def _require_connected(self) -> None:
        if not self.connected:
            raise DeviceError("not connected; call device_connect first")

    def _acquire_scope(self) -> tuple[dict[str, np.ndarray], dict]:
        cfg = self.scope
        if self.backend == "simulator":
            self._phase += 0.7
            data = simulator.simulate_scope(cfg, phase=self._phase)
            meta = {"triggered": True, "source": "simulator"}
        elif self.backend == "sigrok":
            data, meta = self._sigrok_scope()
        elif self.backend == "hantek6022":
            if self._usb is None:
                self.connect()
            self._usb.calibration = self.calibration
            data, meta = self._usb.capture(cfg)
        else:  # pragma: no cover - guarded in connect()
            raise DeviceError(f"backend {self.backend} cannot acquire yet")
        # software trigger alignment (6022 has no hardware trigger)
        src = f"{cfg.trigger.source}_v"
        if cfg.trigger.mode in ("normal", "single") and src in data:
            idx = simulator.find_trigger(data["time_s"], data[src],
                                         cfg.trigger.level_v, cfg.trigger.edge,
                                         cfg.trigger.position)
            meta["trigger_index"] = idx
            meta["triggered"] = idx is not None
            if idx is not None:
                start = max(0, idx - int(cfg.trigger.position * cfg.record_length))
                for k in list(data):
                    data[k] = data[k][start:start + cfg.record_length]
                data["time_s"] = data["time_s"] - data["time_s"][0]
        return data, meta

    def capture(self, kind: str = "scope", label: str = "", theme: str = "") -> dict:
        """Capture one record; write CSV + JSON (+PNG) and return a summary."""
        self._require_connected()
        if kind not in ("scope", "logic"):
            raise DeviceError("kind must be scope or logic")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        cap_id = f"{stamp}-{kind}" + (f"-{label}" if label else "")
        out_dir = self.capture_dir / cap_id
        out_dir.mkdir(parents=True, exist_ok=True)
        if kind == "scope":
            data, meta = self._acquire_scope()
            m = {ch: meas.measure_channel(
                     data["time_s"], data[f"{ch}_v"],
                     full_scale_v=getattr(self.scope, ch).full_scale_v,
                     probe_attenuation=getattr(self.scope, ch).probe_attenuation)
                 for ch in ("ch1", "ch2") if f"{ch}_v" in data}
            if "ch1_v" in data and "ch2_v" in data:
                m["phase_ch2_vs_ch1_deg"] = meas.phase_deg(
                    data["time_s"], data["ch1_v"], data["ch2_v"])
            config = self.scope.to_dict()
            png = render.render_scope(self.scope, data, str(out_dir / "screen.png"), m,
                                      theme=theme or self.theme)
        else:
            data, meta = self._acquire_logic(out_dir)
            names = {int(k): v for k, v in (self.logic.channel_names or {}).items()}
            m = {f"d{c}": {"name": names.get(c, f"D{c}"),
                           "transitions": int(np.sum(np.diff(data[f'd{c}'].astype(int)) != 0)),
                           "duty_cycle": float(np.mean(data[f"d{c}"]))}
                 for c in self.logic.channels if f"d{c}" in data}
            config = self.logic.to_dict()
            png = render.render_logic(self.logic, data, str(out_dir / "screen.png"),
                                      theme=theme or self.theme)
            meta["vcd"] = write_vcd(
                out_dir / "logic.vcd", data["time_s"],
                {c: data[f"d{c}"] for c in self.logic.channels if f"d{c}" in data},
                names=names, sample_rate=self.logic.sample_rate)
        csv_path = out_dir / ("waveform.csv" if kind == "scope" else "logic.csv")
        self._write_csv(csv_path, data)
        summary = {
            "id": cap_id, "kind": kind, "backend": self.backend,
            "timestamp": datetime.now().astimezone().isoformat(),
            "config": config, "meta": meta, "measurements": m,
            "files": {"csv": str(csv_path.resolve()), "png": str(Path(png).resolve()),
                      "json": str((out_dir / "capture.json").resolve())},
            "samples": int(len(data["time_s"])), "theme": theme or self.theme,
        }
        (out_dir / "capture.json").write_text(json.dumps(summary, indent=2, default=str))
        self.last_capture = summary
        return summary

    @staticmethod
    def _write_csv(path: Path, data: dict[str, np.ndarray]) -> None:
        keys = ["time_s"] + [k for k in data if k != "time_s"]
        with path.open("w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(keys)
            for row in zip(*(data[k] for k in keys)):
                writer.writerow([f"{v:.9g}" if isinstance(v, float) else int(v) for v in row])

    def measure(self) -> dict:
        """Measurements of the last capture (captures first if none/stopped)."""
        if self.last_capture is None or self.state == "running":
            return self.capture(kind="scope")["measurements"]
        return self.last_capture["measurements"]

    def spectrum(self, channel: str = "ch1", theme: str = "") -> dict:
        if self.last_capture is None:
            self.capture(kind="scope")
        csv_path = Path(self.last_capture["files"]["csv"])
        data = np.genfromtxt(csv_path, delimiter=",", names=True)
        key = f"{channel}_v"
        if key not in data.dtype.names:
            raise DeviceError(f"{channel} not present in last capture")
        spec = meas.spectrum(data["time_s"], data[key])
        out = {k: v for k, v in spec.items() if not k.startswith("_")}
        spec_csv = csv_path.parent / f"spectrum-{channel}.csv"
        np.savetxt(spec_csv, np.column_stack([spec["_freqs"], spec["_mag_v"]]),
                   delimiter=",", header="frequency_hz,amplitude_v", comments="")
        out["csv"] = str(spec_csv.resolve())
        spec_png = csv_path.parent / f"spectrum-{channel}.png"
        render.render_spectrum(spec["_freqs"], spec["_mag_v"], str(spec_png),
                               channel=channel, theme=theme or self.theme)
        out["png"] = str(spec_png.resolve())
        out["theme"] = theme or self.theme
        return out

    def list_captures(self, limit: int = 20) -> list[dict]:
        if not self.capture_dir.exists():
            return []
        items = []
        for d in sorted(self.capture_dir.iterdir(), reverse=True)[:limit]:
            meta_file = d / "capture.json"
            if meta_file.exists():
                try:
                    j = json.loads(meta_file.read_text())
                    items.append({"id": j["id"], "kind": j["kind"],
                                  "timestamp": j["timestamp"], "files": j["files"]})
                except (ValueError, KeyError):
                    items.append({"id": d.name})
        return items

    # -- sigrok backends --------------------------------------------------
    def _run_sigrok(self, args: list[str], timeout: float = 60.0) -> subprocess.CompletedProcess:
        exe = shutil.which(self.sigrok_cli)
        if not exe:
            raise DeviceError("sigrok-cli not found on PATH")
        return subprocess.run([exe, *args], capture_output=True, text=True,
                              timeout=timeout)

    def sigrok_scan(self) -> dict:
        proc = self._run_sigrok(["--scan"], timeout=30)
        return {"returncode": proc.returncode,
                "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}

    def _sigrok_scope(self) -> tuple[dict[str, np.ndarray], dict]:
        cfg = self.scope
        tmp = self.capture_dir / ".sigrok-scope.csv"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        proc = self._run_sigrok(scope_args(cfg, str(tmp)))
        if proc.returncode != 0 or not tmp.exists():
            raise DeviceError(
                "sigrok-cli scope capture failed (is the H/P switch in H position "
                f"and WinUSB installed?): {proc.stderr.strip()[:500]}")
        enabled = [c for c in ("ch1", "ch2") if getattr(cfg, c).enabled]
        raw = parse_sigrok_csv(tmp.read_text(errors="replace"), len(enabled))
        if len(raw) == 0:
            raise DeviceError("sigrok-cli produced no samples")
        data: dict[str, np.ndarray] = {"time_s": np.arange(len(raw)) / cfg.sample_rate}
        for i, ch in enumerate(enabled):
            data[f"{ch}_v"] = raw[:, i] * getattr(cfg, ch).probe_attenuation
        return data, {"triggered": None, "source": "sigrok hantek-6xxx"}

    def _acquire_logic(self, out_dir: Path) -> tuple[dict[str, np.ndarray], dict]:
        cfg = self.logic
        if self.backend == "simulator":
            return simulator.simulate_logic(cfg), {"source": "simulator"}
        if self.backend != "sigrok":
            raise DeviceError("logic capture needs backend=sigrok (or simulator)")
        names = {int(k): v for k, v in (cfg.channel_names or {}).items()}
        chans = ",".join(f"D{c}={names[c]}" if c in names else f"D{c}"
                         for c in cfg.channels)
        raw_csv = out_dir / "sigrok-raw.csv"
        config = f"samplerate={cfg.sample_rate}"
        if cfg.trigger_channel is not None or cfg.trigger_pattern:
            # fx2lafw pretrigger is captureratio: percent pre-trigger samples
            config += f":captureratio={round(cfg.pretrigger_fraction * 100)}"
        args = ["--driver", "fx2lafw", "--channels", chans,
                "--config", config,
                "--samples", str(cfg.record_length),
                "--output-format", "csv:header=false:label=off",
                "--output-file", str(raw_csv)]
        edge_map = {"rising": "r", "falling": "f", "high": "1", "low": "0",
                    "either": "e"}
        pattern = {int(k): v for k, v in (cfg.trigger_pattern or {}).items()}
        if pattern:
            args += ["--triggers", ",".join(
                f"D{ch}={edge_map[cond]}" for ch, cond in sorted(pattern.items()))]
        elif cfg.trigger_channel is not None:
            args += ["--triggers",
                     f"D{cfg.trigger_channel}={edge_map[cfg.trigger_edge]}"]
        proc = self._run_sigrok(args, timeout=max(60.0, cfg.record_length / cfg.sample_rate + 30))
        if proc.returncode != 0 or not raw_csv.exists():
            raise DeviceError(
                "sigrok-cli logic capture failed (is the H/P switch in P position, "
                f"fx2lafw WinUSB installed?): {proc.stderr.strip()[:500]}")
        raw = parse_sigrok_csv(raw_csv.read_text(errors="replace"),
                               len(cfg.channels))
        if len(raw) == 0:
            raise DeviceError("sigrok-cli produced no logic samples")
        data: dict[str, np.ndarray] = {"time_s": np.arange(len(raw)) / cfg.sample_rate}
        for i, c in enumerate(cfg.channels):
            if i < raw.shape[1]:
                data[f"d{c}"] = raw[:, i].astype(np.uint8)
        return data, {"source": "sigrok fx2lafw", "raw_csv": str(raw_csv.resolve())}


    # -- autoset / trigger waiting / preview / profiles / doctor --------
    def autoset(self) -> dict:
        """Fit V/div (~70% of screen), trigger level (50% Vpp) and sample
        rate (~5 periods per record) to the signal currently present."""
        from .config import SAMPLE_RATES, TIME_PER_DIV, VOLTS_PER_DIV
        self._require_connected()
        data, _ = self._acquire_scope()
        basis = {}
        for ch in ("ch1", "ch2"):
            cfg = getattr(self.scope, ch)
            if not cfg.enabled or f"{ch}_v" not in data:
                continue
            m = meas.measure_channel(data["time_s"], data[f"{ch}_v"])
            basis[ch] = m
            need = m["vpp"] / (0.70 * 8) / cfg.probe_attenuation
            vdiv = next((v for v in VOLTS_PER_DIV if v >= need), VOLTS_PER_DIV[-1])
            self.set_channel(ch, volts_per_div=vdiv)
        src = self.scope.trigger.source
        if src in basis:
            m = basis[src]
            self.set_trigger(level_v=(m["vmax"] + m["vmin"]) / 2.0)
            freq = m.get("frequency_hz")
            if freq:
                want_rate = self.scope.record_length * freq / 5.0
                rates = [r for r in SAMPLE_RATES
                         if not (self.scope.ch1.enabled and self.scope.ch2.enabled)
                         or r <= 15_000_000]
                rate = min(rates, key=lambda r: abs(r - want_rate))
                duration = self.scope.record_length / rate
                tdiv = min(TIME_PER_DIV, key=lambda x: abs(x - duration / 10))
                self.set_scope(sample_rate=int(rate), time_per_div=tdiv)
        return {"config": self.get_config(), "basis": basis}

    def wait_trigger(self, timeout_s: float = 10.0, poll_s: float = 0.05,
                     label: str = "") -> dict:
        """Wait until the trigger condition occurs, then capture.
        Returns {triggered: bool, ...}; on timeout nothing is captured."""
        self._require_connected()
        deadline = time.time() + max(0.0, timeout_s)
        src = f"{self.scope.trigger.source}_v"
        attempts = 0
        while True:
            attempts += 1
            data, _ = self._acquire_scope()
            if src in data and simulator.find_trigger(
                    data["time_s"], data[src], self.scope.trigger.level_v,
                    self.scope.trigger.edge, 0.0) is not None:
                result = self.capture(kind="scope", label=label)
                return {"triggered": True, "attempts": attempts, "capture": result}
            if time.time() >= deadline:
                return {"triggered": False, "attempts": attempts,
                        "timeout_s": timeout_s}
            time.sleep(max(0.0, poll_s))

    def force_trigger(self, label: str = "") -> dict:
        """Capture immediately, regardless of the trigger condition."""
        result = self.capture(kind="scope", label=label)
        result["meta"]["forced"] = True
        return result

    def waveform_preview(self, points: int = 200, kind: str = "scope") -> dict:
        """Downsampled waveform as JSON lists (min/max preserving buckets
        for scope, stride for logic), for agents that cannot see images."""
        if self.last_capture is None or self.last_capture["kind"] != kind:
            self.capture(kind=kind)
        csv_path = Path(self.last_capture["files"]["csv"])
        data = np.genfromtxt(csv_path, delimiter=",", names=True)
        names = list(data.dtype.names)
        n = len(data[names[0]])
        points = max(10, min(int(points), 5000))
        out: dict = {"capture_id": self.last_capture["id"], "samples": int(n),
                     "points": min(points, n)}
        if n <= points:
            idx = np.arange(n)
            for name in names:
                out[name] = [round(float(x), 6) for x in np.atleast_1d(data[name])]
            return out
        buckets = np.array_split(np.arange(n), points)
        out["time_s"] = [round(float(data["time_s"][b[len(b) // 2]]), 9) for b in buckets]
        for name in names[1:]:
            col = np.atleast_1d(data[name]).astype(float)
            if kind == "scope":
                out[name] = [round(float(col[b][np.argmax(np.abs(col[b]))]), 6)
                             for b in buckets]
            else:
                out[name] = [int(col[b[len(b) // 2]]) for b in buckets]
        return out

    def _profiles(self) -> ProfileStore:
        return ProfileStore(self.capture_dir / "profiles.json")

    def profile_save(self, name: str) -> dict:
        return self._profiles().save(
            name, {"scope": self.scope.to_dict(), "logic": self.logic.to_dict(),
                   "backend": self.backend})

    def profile_load(self, name: str) -> dict:
        from .config import ScopeConfig, logic_from_dict
        saved = self._profiles().load(name)
        with self._lock:
            self.scope = ScopeConfig.from_dict(saved.get("scope", {}))
            self.logic = logic_from_dict(saved.get("logic", {}))
        return {"loaded": name, "config": self.get_config()}

    def profile_list(self) -> dict:
        return {"profiles": self._profiles().list()}


    def set_theme(self, theme: str) -> dict:
        render.get_theme(theme)  # raises with the valid list
        self.theme = theme.lower()
        return {"theme": self.theme, "themes": sorted(render.THEMES)}

    def doctor(self) -> dict:
        return doctor_mod.diagnose(self.sigrok_cli, self.backend)



    def decode(self, protocol: str, mapping: dict, params: dict | None = None) -> dict:
        """Decode a protocol (uart/spi/i2c/can/onewire) from the last logic
        capture (capturing first if needed). Writes transactions JSON+CSV
        next to the capture and returns them."""
        if self.last_capture is None or self.last_capture["kind"] != "logic":
            self.capture(kind="logic")
        csv_path = Path(self.last_capture["files"]["csv"])
        data = np.genfromtxt(csv_path, delimiter=",", names=True)
        channels = {}
        for name in data.dtype.names:
            if name.startswith("d") and name[1:].isdigit():
                channels[int(name[1:])] = np.atleast_1d(data[name]).astype(int)
        transactions = decoders_mod.decode(
            protocol, np.atleast_1d(data["time_s"]), channels,
            {k: int(v) for k, v in mapping.items()}, params or {})
        out_json = csv_path.parent / f"decode-{protocol}.json"
        out_csv = csv_path.parent / f"decode-{protocol}.csv"
        out_json.write_text(json.dumps(transactions, indent=2, default=str))
        keys = sorted({k for tx in transactions for k in tx})
        with out_csv.open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=keys)
            writer.writeheader()
            for tx in transactions:
                writer.writerow({k: tx.get(k) for k in keys})
        return {"protocol": protocol, "capture_id": self.last_capture["id"],
                "count": len(transactions), "transactions": transactions,
                "files": {"json": str(out_json.resolve()),
                          "csv": str(out_csv.resolve())}}


    # -- calibration ------------------------------------------------------
    def calibration_status(self) -> dict:
        ini = find_ini()
        return {"loaded": self.calibration.to_dict(),
                "ini_found": str(ini) if ini else None}

    def calibration_load(self, path: str = "") -> dict:
        target = Path(path) if path else find_ini()
        if target is None or not Path(target).exists():
            raise DeviceError(
                "no OpenHantek calibration .ini found (looked in the default "
                "OpenHantek config dir); pass an explicit path")
        self.calibration = load_ini(target)
        return self.calibration_status()

    def calibrate_offset(self, inputs_shorted: bool = False,
                         write_ini_file: bool = False) -> dict:
        """Guided offset calibration: with both inputs shorted, measure the
        mean at every V/div step and store it as the offset correction
        (ADC counts). Writes the .ini only when asked; never EEPROM."""
        if not inputs_shorted:
            raise DeviceError(
                "short both inputs (or 50 ohm terminators) and call again "
                "with inputs_shorted=true")
        self._require_connected()
        from .calibration import VOLTAGE_SCALE, VDIV_MV
        saved = self.scope
        measured = {}
        try:
            for mv in VDIV_MV:
                self.set_channel("ch1", volts_per_div=mv / 1000)
                if self.scope.ch2.enabled:
                    self.set_channel("ch2", volts_per_div=mv / 1000)
                data, _ = self._acquire_scope()
                for ch_idx, ch in enumerate(("ch1", "ch2")):
                    if f"{ch}_v" in data:
                        mean_v = float(np.mean(data[f"{ch}_v"]))
                        counts = mean_v * VOLTAGE_SCALE[mv] / \
                            getattr(self.scope, ch).probe_attenuation
                        self.calibration.offset[(ch_idx, mv)] = round(counts, 2)
                        measured[f"{ch}/{mv}mV"] = round(counts, 2)
        finally:
            with self._lock:
                self.scope = saved
        result = {"measured_offset_counts": measured,
                  "calibration": self.calibration.to_dict()}
        if write_ini_file:
            target = find_ini() or (self.capture_dir / "calibration.ini")
            result["ini_written"] = write_ini(self.calibration, target)
        return result

    def write_eeprom(self, confirm: str = "") -> dict:
        """Write calibration bytes to the scope EEPROM. Explicit and
        guarded: requires confirm='WRITE_EEPROM' and the USB backend."""
        if confirm != "WRITE_EEPROM":
            raise DeviceError("refusing: pass confirm='WRITE_EEPROM' to write EEPROM")
        if self.backend != "hantek6022" or self._usb is None:
            raise DeviceError("EEPROM write needs backend=hantek6022 connected")
        # offset/gain bytes in EEPROM layout (see calibration.py); neutral
        # 0x80 where we have no measured value.
        from .calibration import VDIV_MV
        payload = bytes(
            int(max(0, min(255, round(128 + self.calibration.offset_for(ch, mv)))))
            for mv in VDIV_MV for ch in (0, 1))
        self._usb.write_eeprom_calibration(payload)
        return {"eeprom_written_bytes": len(payload), "offset": 8}

    # -- trend (long acquisition statistics) -----------------------------
    def trend_capture(self, duration_s: float = 60.0, window_s: float = 1.0,
                      label: str = "trend", realtime: bool = True) -> dict:
        """Long acquisition as per-window statistics (min/max/mean/RMS/Vpp/
        frequency per channel) streamed to CSV; memory stays flat no
        matter how long it runs."""
        self._require_connected()
        if duration_s <= 0 or window_s <= 0 or window_s > duration_s:
            raise DeviceError("need 0 < window_s <= duration_s")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = self.capture_dir / f"{stamp}-trend-{label}"
        out_dir.mkdir(parents=True, exist_ok=True)
        csv_path = out_dir / "trend.csv"
        windows = int(duration_s // window_s)
        rows = []
        start = time.time()
        with csv_path.open("w", newline="") as fh:
            writer = None
            for i in range(windows):
                t0 = time.time()
                data, _ = self._acquire_scope()
                row: dict = {"window": i, "t_offset_s": round(i * window_s, 6),
                             "timestamp": datetime.now().astimezone().isoformat()}
                for ch in ("ch1", "ch2"):
                    if f"{ch}_v" in data:
                        m = meas.measure_channel(data["time_s"], data[f"{ch}_v"])
                        for key in ("vmin", "vmax", "vavg_dc", "vrms", "vpp",
                                    "frequency_hz"):
                            row[f"{ch}_{key}"] = m[key]
                if writer is None:
                    writer = csv.DictWriter(fh, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
                fh.flush()
                rows.append(row)
                if realtime:
                    elapsed = time.time() - t0
                    if elapsed < window_s and i < windows - 1:
                        time.sleep(window_s - elapsed)
        summary = {"id": out_dir.name, "kind": "trend", "windows": windows,
                   "duration_s": duration_s, "window_s": window_s,
                   "elapsed_s": time.time() - start,
                   "files": {"csv": str(csv_path.resolve())},
                   "first": rows[0] if rows else None,
                   "last": rows[-1] if rows else None}
        (out_dir / "capture.json").write_text(json.dumps(
            {**summary, "config": self.scope.to_dict()}, indent=2, default=str))
        return summary

    def _set_parameter(self, path: str, value) -> None:
        """Set one dotted config parameter, e.g. cal_output_hz,
        trigger.level_v, ch1.volts_per_div, logic.sample_rate."""
        parts = path.split(".")
        if len(parts) == 1:
            self.set_scope(**{parts[0]: value})
        elif parts[0] in ("ch1", "ch2") and len(parts) == 2:
            self.set_channel(parts[0], **{parts[1]: value})
        elif parts[0] == "trigger" and len(parts) == 2:
            self.set_trigger(**{parts[1]: value})
        elif parts[0] == "logic" and len(parts) == 2:
            self.set_logic(**{parts[1]: value})
        elif parts[0] == "scope" and len(parts) == 2:
            self.set_scope(**{parts[1]: value})
        else:
            raise DeviceError(f"unknown sweep parameter path: {path}")

    def _check_assert(self, spec: dict) -> dict:
        """Evaluate {measurement: 'ch1.frequency_hz', min/max/equals}
        against the last capture. Never raises; returns pass/fail."""
        path = spec.get("measurement", "")
        value = (self.last_capture or {}).get("measurements", {})
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        ok = value is not None
        if ok and "min" in spec:
            ok = ok and value >= spec["min"]
        if ok and "max" in spec:
            ok = ok and value <= spec["max"]
        if ok and "equals" in spec:
            ok = ok and value == spec["equals"]
        if ok and "approx" in spec:
            ok = ok and abs(value - spec["approx"]) <= spec.get("tol", 0.0)
        return {"measurement": path, "value": value, "spec": spec, "passed": bool(ok)}


    @staticmethod
    def _experiment_report(manifest: dict) -> str:
        lines = [f"# Experiment {manifest['id']}", "",
                 f"- Passed: **{manifest.get('passed')}**",
                 f"- Duration: {manifest['finished'] - manifest['started']:.2f} s",
                 f"- Steps recorded: {len(manifest['results'])}", ""]
        captures = [r["capture"] for r in manifest["results"] if "capture" in r]
        if captures:
            lines += ["## Captures", "",
                      "| id | kind | samples | measurements | csv |",
                      "|---|---|---|---|---|"]
            for c in captures:
                meas_txt = "; ".join(
                    f"{ch} Vpp={m['vpp']:.4g} f={m.get('frequency_hz')}"
                    for ch, m in c["measurements"].items()
                    if isinstance(m, dict) and "vpp" in m)
                lines.append(f"| {c['id']} | {c['kind']} | {c['samples']} | "
                             f"{meas_txt} | {c['files']['csv']} |")
            lines.append("")
        if manifest.get("asserts"):
            lines += ["## Asserts", "", "| measurement | value | spec | passed |",
                      "|---|---|---|---|"]
            for a in manifest["asserts"]:
                lines.append(f"| {a['measurement']} | {a['value']} | "
                             f"{json.dumps(a['spec'])} | {a['passed']} |")
            lines.append("")
        return "\n".join(lines) + "\n"

    # -- experiments ------------------------------------------------------
    def experiment_run(self, steps, label: str = "experiment") -> dict:
        # accept a template envelope {"meta": {...}, "steps": [...]} too
        meta = {}
        if isinstance(steps, dict):
            meta = steps.get("meta", {})
            label = meta.get("id", label) if label == "experiment" else label
            steps = steps.get("steps", [])
        """Run a declarative sequence: [{set:{...}}, {capture:{kind,label}},
        {measure:{}}, {wait_s:1}, {repeat:n, steps:[...]}]. Returns a manifest."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        manifest: dict = {"id": f"{stamp}-{label}", "meta": meta, "started": time.time(), "results": [], "asserts": []}

        def run(step_list: list[dict]) -> None:
            for step in step_list:
                if "repeat" in step:
                    for _ in range(int(step["repeat"])):
                        run(step.get("steps", []))
                elif "set_scope" in step:
                    manifest["results"].append({"set_scope": self.set_scope(**step["set_scope"])})
                elif "set_channel" in step:
                    kw = dict(step["set_channel"])
                    manifest["results"].append(
                        {"set_channel": self.set_channel(kw.pop("channel"), **kw)})
                elif "set_trigger" in step:
                    manifest["results"].append({"set_trigger": self.set_trigger(**step["set_trigger"])})
                elif "set_logic" in step:
                    manifest["results"].append({"set_logic": self.set_logic(**step["set_logic"])})
                elif "capture" in step:
                    kw = step["capture"] or {}
                    manifest["results"].append({"capture": self.capture(**kw)})
                elif "measure" in step:
                    manifest["results"].append({"measure": self.measure()})
                elif "wait_s" in step:
                    time.sleep(min(float(step["wait_s"]), 3600.0))
                    manifest["results"].append({"wait_s": step["wait_s"]})
                elif "sweep" in step:
                    spec = step["sweep"]
                    for value in spec["values"]:
                        self._set_parameter(spec["parameter"], value)
                        manifest["results"].append(
                            {"sweep": {spec["parameter"]: value}})
                        run(spec.get("steps", [{"capture": {"kind": "scope"}}]))
                elif "assert" in step:
                    check = self._check_assert(step["assert"])
                    manifest["asserts"].append(check)
                    manifest["results"].append({"assert": check})
                elif "trend" in step:
                    manifest["results"].append(
                        {"trend": self.trend_capture(**(step["trend"] or {}))})
                elif "decode" in step:
                    kw = step["decode"] or {}
                    manifest["results"].append({"decode": self.decode(
                        kw["protocol"], kw.get("mapping", {}), kw.get("params", {}))})
                elif "autoset" in step:
                    manifest["results"].append({"autoset": self.autoset()})
                elif "start" in step:
                    manifest["results"].append({"start": self.start()})
                elif "stop" in step:
                    manifest["results"].append({"stop": self.stop()})
                else:
                    raise DeviceError(f"unknown experiment step: {step}")

        run(steps)
        manifest["finished"] = time.time()
        manifest["passed"] = all(a["passed"] for a in manifest["asserts"])
        report = self._experiment_report(manifest)
        report_path = self.capture_dir / f"{manifest['id']}-report.md"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report)
        manifest["report_file"] = str(report_path.resolve())
        out = self.capture_dir / f"{manifest['id']}-manifest.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(manifest, indent=2, default=str))
        manifest["manifest_file"] = str(out.resolve())
        return manifest


def manager_from_env() -> DeviceManager:
    return DeviceManager(
        backend=os.environ.get("OPENHANTEK_MCP_BACKEND", "simulator"),
        capture_dir=os.environ.get("OPENHANTEK_MCP_CAPTURE_DIR", "captures"),
        sigrok_cli=os.environ.get("OPENHANTEK_MCP_SIGROK_CLI", "sigrok-cli"),
    )
