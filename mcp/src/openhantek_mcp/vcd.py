"""Value Change Dump (VCD) export for logic captures.

Opens in PulseView / GTKWave. Only value changes are written, so long
captures stay small.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np


def write_vcd(path: str | Path, t: np.ndarray, channels: dict[int, np.ndarray],
              names: dict[int, str] | None = None, sample_rate: int = 1_000_000) -> str:
    names = names or {}
    ids = {ch: chr(33 + i) for i, ch in enumerate(sorted(channels))}
    # timescale: 1 sample = 1/sample_rate seconds; express in ns if exact-ish
    lines = [
        f"$date {datetime.now().astimezone().isoformat()} $end",
        "$version OpenHantek MCP $end",
        "$timescale 1ns $end",
        "$scope module logic $end",
    ]
    for ch in sorted(channels):
        lines.append(f"$var wire 1 {ids[ch]} {names.get(ch, f'D{ch}')} $end")
    lines += ["$upscope $end", "$enddefinitions $end", "#0", "$dumpvars"]
    for ch in sorted(channels):
        lines.append(f"{int(channels[ch][0])}{ids[ch]}")
    lines.append("$end")
    ns_per_sample = 1e9 / sample_rate
    last = {ch: int(channels[ch][0]) for ch in channels}
    # collect changes
    changes: dict[int, list[tuple[int, int]]] = {}
    for ch in sorted(channels):
        v = np.asarray(channels[ch]).astype(int)
        idx = np.where(np.diff(v) != 0)[0] + 1
        for i in idx:
            changes.setdefault(int(i), []).append((ch, int(v[i])))
    for i in sorted(changes):
        lines.append(f"#{int(round(i * ns_per_sample))}")
        for ch, val in changes[i]:
            lines.append(f"{val}{ids[ch]}")
            last[ch] = val
    Path(path).write_text("\n".join(lines) + "\n")
    return str(Path(path).resolve())
