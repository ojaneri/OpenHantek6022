"""OpenHantek6022 calibration: .ini file + EEPROM byte conversions.

Format taken from the upstream C++ source (hantekdsocontrol.cpp,
modelDSO6022.cpp): QSettings IniFormat file
``DSO-6022BE_<serial>_calibration.ini`` (also for the BL) in
``%APPDATA%\\OpenHantek`` on Windows, ``~/.config/OpenHantek`` elsewhere,
with groups [offset]/[gain] -> ch0/ch1 -> "<mV>mV" keys for the eight
V/div steps. Offset values are in ADC counts, gain values are factors.

Conversion (convertRawDataToSamples):
    volts = (counts - eeprom_offset - ini_offset) * ini_gain
            / voltage_scale * eeprom_gain * probe_attenuation
"""
from __future__ import annotations

import configparser
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

VDIV_MV = [20, 50, 100, 200, 500, 1000, 2000, 5000]
HW_GAIN = {20: 10, 50: 10, 100: 10, 200: 5, 500: 2, 1000: 1, 2000: 1, 5000: 1}
VOLTAGE_SCALE = {20: 250.0, 50: 250.0, 100: 250.0, 200: 126.25,
                 500: 49.50, 1000: 24.75, 2000: 24.75, 5000: 24.75}


def byte_to_gain(byte: int) -> float:
    """EEPROM gain byte -> factor (0x00/0xFF invalid -> 1.0)."""
    if byte in (0x00, 0xFF):
        return 1.0
    return 0.75 + (byte - 1) * 0.002 if byte <= 0x80 else 1.0 + (byte - 0x80) * 0.002


def bytes_to_offset(raw: int, fine: int) -> float:
    """EEPROM offset bytes -> ADC counts (0x80 = 0 V, offset binary)."""
    if raw not in (0x00, 0xFF) and fine not in (0x00, 0xFF):
        return raw + (fine - 0x80) / 250.0
    return 128.0


@dataclass
class Calibration:
    offset: dict = field(default_factory=dict)  # {(ch, vdiv_mv): counts}
    gain: dict = field(default_factory=dict)    # {(ch, vdiv_mv): factor}
    replace_eeprom: bool = False
    source: str = "defaults (no calibration file)"

    def offset_for(self, ch: int, vdiv_mv: int) -> float:
        return float(self.offset.get((ch, vdiv_mv), 0.0))

    def gain_for(self, ch: int, vdiv_mv: int) -> float:
        return float(self.gain.get((ch, vdiv_mv), 1.0))

    def counts_to_volts(self, counts, ch: int, vdiv_mv: int,
                        probe_attenuation: float = 1.0,
                        eeprom_offset: float = 128.0,
                        eeprom_gain: float = 1.0) -> np.ndarray:
        counts = np.asarray(counts, dtype=float)
        return ((counts - eeprom_offset - self.offset_for(ch, vdiv_mv))
                * self.gain_for(ch, vdiv_mv)
                / VOLTAGE_SCALE[vdiv_mv] * eeprom_gain * probe_attenuation)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "replace_eeprom": self.replace_eeprom,
            "offset": {f"ch{ch}/{mv}mV": v for (ch, mv), v in sorted(self.offset.items())},
            "gain": {f"ch{ch}/{mv}mV": v for (ch, mv), v in sorted(self.gain.items())},
        }


def default_ini_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", "~")) / "OpenHantek"
    return Path.home() / ".config" / "OpenHantek"


def find_ini(serial: str | None = None, directory: str | Path | None = None) -> Path | None:
    directory = Path(directory) if directory else default_ini_dir()
    if serial:
        for model in ("DSO-6022BE", "DSO-6022BL"):
            candidate = directory / f"{model}_{serial}_calibration.ini"
            if candidate.exists():
                return candidate
        return None
    matches = sorted(directory.glob("*_calibration.ini")) if directory.exists() else []
    return matches[0] if matches else None


def load_ini(path: str | Path) -> Calibration:
    """Parse an OpenHantek calibration .ini (both QSettings layouts:
    [offset\\ch0] sections and [offset] with ch0\\20mV keys)."""
    parser = configparser.ConfigParser()
    parser.optionxform = str
    if not parser.read(path):
        raise FileNotFoundError(f"calibration file not readable: {path}")
    cal = Calibration(source=str(path))

    def read_group(group: str, target: dict) -> None:
        for section in parser.sections():
            parts = section.replace("/", "\\").split("\\")
            for key, value in parser.items(section):
                key_parts = key.replace("/", "\\").split("\\")
                all_parts = parts + key_parts
                if len(all_parts) != 3 or all_parts[0].lower() != group:
                    continue
                ch_part, mv_part = all_parts[1].lower(), all_parts[2]
                if not ch_part.startswith("ch") or not mv_part.endswith("mV"):
                    continue
                try:
                    target[(int(ch_part[2:]), int(mv_part[:-2]))] = float(value)
                except ValueError:
                    continue

    read_group("offset", cal.offset)
    read_group("gain", cal.gain)
    if parser.has_section("eeprom"):
        cal.replace_eeprom = parser.getboolean(
            "eeprom", "replace_eeprom", fallback=False)
    return cal


def write_ini(cal: Calibration, path: str | Path) -> str:
    """Write calibration in the QSettings layout OpenHantek reads."""
    lines: list[str] = []
    for group, values, default in (("offset", cal.offset, 0.0),
                                   ("gain", cal.gain, 1.0)):
        for ch in (0, 1):
            lines.append(f"[{group}\\ch{ch}]")
            for mv in VDIV_MV:
                lines.append(f"{mv}mV={values.get((ch, mv), default):.2f}")
            lines.append("")
    lines += ["[eeprom]", f"replace_eeprom={'true' if cal.replace_eeprom else 'false'}", ""]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines))
    return str(Path(path).resolve())
