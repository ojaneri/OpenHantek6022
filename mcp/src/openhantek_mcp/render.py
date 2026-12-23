"""Render captures as scope / logic / spectrum screen images (PNG).

Themes: ``dark`` (default, unchanged), ``light`` (paper), ``classic``
(analog phosphor scope), ``mono`` (print B/W), ``midnight`` (modern
blue/violet). Every render accepts ``theme=``; the session default comes
from ``set_theme`` / ``$OPENHANTEK_MCP_THEME``.
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .config import LogicConfig, ScopeConfig  # noqa: E402

THEMES: dict[str, dict] = {
    "dark": {  # default, as originally shipped
        "bg": "#101418", "panel": "#161c24", "grid": "#2a333f",
        "spine": "#3a4552", "text": "#e6edf3", "muted": "#c9d1d9",
        "ch1": "#ffd23f", "ch2": "#4cc9f0", "logic": "#7ee787",
        "trigger": "#ff6b6b", "spectrum": "#4cc9f0", "peak": "#ff6b6b",
        "font": "DejaVu Sans",
    },
    "light": {
        "bg": "#ffffff", "panel": "#f2f4f7", "grid": "#d8dee6",
        "spine": "#9aa7b4", "text": "#14202e", "muted": "#45566a",
        "ch1": "#d97706", "ch2": "#0369a1", "logic": "#15803d",
        "trigger": "#dc2626", "spectrum": "#0369a1", "peak": "#dc2626",
        "font": "DejaVu Sans",
    },
    "classic": {  # analog phosphor oscilloscope
        "bg": "#04140a", "panel": "#07220f", "grid": "#14532d",
        "spine": "#1d6b3c", "text": "#b7f4c7", "muted": "#6fce8b",
        "ch1": "#39ff6a", "ch2": "#a3e635", "logic": "#39ff6a",
        "trigger": "#facc15", "spectrum": "#39ff6a", "peak": "#facc15",
        "font": "DejaVu Sans Mono",
    },
    "mono": {  # print / publication, high-contrast B/W
        "bg": "#ffffff", "panel": "#ffffff", "grid": "#cccccc",
        "spine": "#000000", "text": "#000000", "muted": "#333333",
        "ch1": "#000000", "ch2": "#666666", "logic": "#000000",
        "trigger": "#000000", "spectrum": "#000000", "peak": "#000000",
        "font": "DejaVu Serif",
    },
    "midnight": {
        "bg": "#0b1026", "panel": "#141b3d", "grid": "#26306b",
        "spine": "#3d4a9e", "text": "#e8eaff", "muted": "#aab4e8",
        "ch1": "#f472b6", "ch2": "#38bdf8", "logic": "#34d399",
        "trigger": "#fbbf24", "spectrum": "#a78bfa", "peak": "#f472b6",
        "font": "DejaVu Sans",
    },
}
DEFAULT_THEME = "dark"


def get_theme(name: str | None = None) -> dict:
    name = (name or DEFAULT_THEME).lower()
    if name not in THEMES:
        raise ValueError(f"unknown theme {name!r}; use one of {sorted(THEMES)}")
    return THEMES[name]


def _eng(value: float, unit: str) -> str:
    for scale, prefix in [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")]:
        if abs(value) >= scale:
            return f"{value / scale:.4g} {prefix}{unit}"
    return f"{value:.4g} {unit}"


def _style_ax(ax, th: dict) -> None:
    ax.set_facecolor(th["bg"])
    ax.tick_params(colors=th["muted"], labelsize=8)
    for spine in ax.spines.values():
        spine.set_color(th["spine"])
    ax.grid(True, color=th["grid"], lw=0.6)


def render_scope(cfg: ScopeConfig, data: dict[str, np.ndarray], path: str,
                 measurements: dict | None = None, title: str = "",
                 theme: str | None = None) -> str:
    th = get_theme(theme)
    t = data["time_s"]
    with plt.rc_context({"font.family": th["font"]}):
        fig, ax = plt.subplots(figsize=(12, 7), dpi=110)
        fig.patch.set_facecolor(th["bg"])
        _style_ax(ax, th)
        colors = {"ch1_v": th["ch1"], "ch2_v": th["ch2"]}
        styles = {"ch1_v": "-", "ch2_v": "--" if theme == "mono" else "-"}
        for key in ("ch1_v", "ch2_v"):
            if key in data:
                label = key[:3].upper()
                ch = cfg.ch1 if key == "ch1_v" else cfg.ch2
                ax.plot(t, data[key], color=colors[key], lw=1.1, ls=styles[key],
                        label=f"{label} {_eng(ch.volts_per_div * ch.probe_attenuation, 'V')}/div")
        ax.set_xlim(t[0], t[-1])
        divs_x = np.linspace(t[0], t[-1], 11)
        ax.set_xticks(divs_x)
        ax.set_xticklabels([_eng(v, "s") for v in divs_x], color=th["muted"], fontsize=8)
        ax.axhline(cfg.trigger.level_v, color=th["trigger"], lw=0.9, ls="--",
                   label=f"trig {cfg.trigger.source.upper()} {cfg.trigger.level_v:.3g} V {cfg.trigger.edge}")
        ax.set_ylabel("V", color=th["muted"])
        head = title or "Hantek 6022BL"
        ax.set_title(
            f"{head}  |  {_eng(cfg.sample_rate, 'S/s')}  |  {_eng(cfg.time_per_div, 's')}/div"
            f"  |  {len(t)} samples",
            color=th["text"], fontsize=11, loc="left")
        if measurements:
            lines = []
            for ch, m in measurements.items():
                if isinstance(m, dict) and "vpp" in m:
                    freq = _eng(m["frequency_hz"], "Hz") if m.get("frequency_hz") else "-"
                    lines.append(f"{ch.upper()}: Vpp={m['vpp']:.4g} V  Vrms={m['vrms']:.4g} V  f={freq}")
            if lines:
                ax.text(0.01, 0.02, "\n".join(lines), transform=ax.transAxes,
                        color=th["text"], fontsize=9, family="monospace",
                        bbox=dict(facecolor=th["panel"], edgecolor=th["spine"], alpha=0.9))
        leg = ax.legend(loc="upper right", fontsize=8,
                        facecolor=th["panel"], edgecolor=th["spine"])
        for text in leg.get_texts():
            text.set_color(th["text"])
        fig.tight_layout()
        fig.savefig(path, facecolor=fig.get_facecolor())
        plt.close(fig)
    return path


def render_logic(cfg: LogicConfig, data: dict[str, np.ndarray], path: str,
                 title: str = "", theme: str | None = None) -> str:
    th = get_theme(theme)
    t = data["time_s"]
    chans = [c for c in cfg.channels if f"d{c}" in data]
    names = {int(k): v for k, v in (cfg.channel_names or {}).items()}
    with plt.rc_context({"font.family": th["font"]}):
        fig, axes = plt.subplots(len(chans), 1,
                                 figsize=(12, max(2.5, 0.55 * len(chans))),
                                 dpi=110, sharex=True, squeeze=False)
        fig.patch.set_facecolor(th["bg"])
        for ax, ch in zip(axes[:, 0], chans):
            _style_ax(ax, th)
            ax.step(t, data[f"d{ch}"], where="post", color=th["logic"], lw=1.0)
            ax.set_ylim(-0.25, 1.35)
            ax.set_yticks([0, 1])
            ax.set_ylabel(names.get(ch, f"D{ch}"), color=th["muted"],
                          fontsize=8, rotation=0, labelpad=30)
            ax.tick_params(labelsize=7)
        axes[-1, 0].set_xlabel("time (s)", color=th["muted"])
        fig.suptitle(title or f"Hantek 6022BL logic  |  {_eng(cfg.sample_rate, 'S/s')}  |  {len(t)} samples",
                     color=th["text"], fontsize=11, x=0.02, ha="left")
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        fig.savefig(path, facecolor=fig.get_facecolor())
        plt.close(fig)
    return path


def render_spectrum(freqs: np.ndarray, mag_v: np.ndarray, path: str,
                    channel: str = "ch1", theme: str | None = None,
                    title: str = "") -> str:
    """FFT magnitude: log-frequency axis, amplitude in dB relative to the
    dominant peak (annotated), which reads well from audio to RF."""
    th = get_theme(theme)
    freqs = np.asarray(freqs, float)
    mag_v = np.asarray(mag_v, float)
    peak = int(np.argmax(mag_v[1:]) + 1) if len(mag_v) > 1 else 0
    peak_f, peak_a = float(freqs[peak]), float(mag_v[peak])
    with np.errstate(divide="ignore"):
        db = 20 * np.log10(np.maximum(mag_v, 1e-12) / max(peak_a, 1e-12))
    mask = freqs > 0
    with plt.rc_context({"font.family": th["font"]}):
        fig, ax = plt.subplots(figsize=(12, 6), dpi=110)
        fig.patch.set_facecolor(th["bg"])
        _style_ax(ax, th)
        ax.semilogx(freqs[mask], db[mask], color=th["spectrum"], lw=1.1)
        ax.plot([peak_f], [0.0], marker="o", color=th["peak"], ms=7)
        ax.annotate(f"peak {_eng(peak_f, 'Hz')}, {peak_a:.4g} V",
                    xy=(peak_f, 0.0), xytext=(12, -18),
                    textcoords="offset points", color=th["text"], fontsize=10,
                    arrowprops=dict(arrowstyle="->", color=th["peak"]))
        ax.set_ylim(-100, 5)
        ax.set_xlabel("frequency (Hz, log)", color=th["muted"])
        ax.set_ylabel("amplitude (dB rel. peak)", color=th["muted"])
        ax.set_title(title or f"Hantek 6022BL spectrum {channel.upper()}",
                     color=th["text"], fontsize=11, loc="left")
        fig.tight_layout()
        fig.savefig(path, facecolor=fig.get_facecolor())
        plt.close(fig)
    return path
