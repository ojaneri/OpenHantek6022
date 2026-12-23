"""Robust sigrok-cli command building and CSV parsing.

Grounded in the sigrok wiki: hantek-6xxx takes samplerate globally and
vdiv per channel group (`-c channel_group=CH1:vdiv=100mV`); fx2lafw
takes samplerate:captureratio and --triggers D0=r,D1=1. CSV output may
carry ';' comment/header lines and an optional leading time column.
"""
from __future__ import annotations

import numpy as np


def vdiv_str(volts_per_div: float) -> str:
    mv = int(round(volts_per_div * 1000))
    return f"{mv}mV" if mv < 1000 else f"{mv // 1000}V"


def scope_args(cfg, out_file: str) -> list[str]:
    enabled = [c for c in ("ch1", "ch2") if getattr(cfg, c).enabled]
    args = ["--driver", "hantek-6xxx",
            "--channels", ",".join(c.upper() for c in enabled),
            "--config", f"samplerate={cfg.sample_rate}"]
    for ch in enabled:  # vdiv is a per-channel-group option
        args += ["--config",
                 f"channel_group={ch.upper()}:vdiv="
                 f"{vdiv_str(getattr(cfg, ch).volts_per_div)}"]
    args += ["--samples", str(int(cfg.record_length * 1.5)),
             "--output-format", "csv:header=false:label=off",
             "--output-file", out_file]
    return args


def parse_sigrok_csv(text: str, n_channels: int) -> np.ndarray:
    """Parse sigrok CSV into an (n, n_channels) float array.

    Skips ';'/'#' comments and non-numeric header rows; drops a leading
    time column when there is exactly one extra column."""
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line[0] in ";#":
            continue
        parts = [p.strip() for p in line.replace(";", ",").split(",")]
        try:
            rows.append([float(p) for p in parts if p != ""])
        except ValueError:
            continue  # header / label row
    if not rows:
        return np.empty((0, n_channels))
    width = max(len(r) for r in rows)
    arr = np.array([r + [np.nan] * (width - len(r)) for r in rows], dtype=float)
    if arr.shape[1] == n_channels + 1:
        arr = arr[:, 1:]  # leading time column
    elif arr.shape[1] > n_channels:
        arr = arr[:, :n_channels]
    return arr
