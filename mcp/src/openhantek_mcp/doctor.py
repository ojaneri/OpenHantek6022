"""Environment / hardware diagnosis (`doctor` tool).

Best-effort and read-only: finds sigrok-cli, enumerates known USB IDs
(lsusb on Linux, PnP devices on Windows), parses `sigrok-cli --scan`,
infers the H/P switch position and returns concrete next steps.
The parsers are pure functions so they are unit-testable anywhere.
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys

# USB VID:PID -> meaning for a 6022BL in each mode/firmware state.
KNOWN_IDS = {
    "04b4:602a": "6022BL scope, no firmware yet (H position)",
    "04b5:602a": "6022BL scope, OpenHantek firmware loaded (H position)",
    "04b4:6022": "6022BE scope, no firmware yet",
    "04b5:6022": "6022BE scope, OpenHantek firmware loaded",
    "0925:3881": "6022BL logic analyzer, no firmware yet (P position, Saleae ID)",
    "1d50:608d": "fx2lafw logic analyzer, firmware loaded (P position)",
}
_ID_RE = re.compile(r"\b([0-9a-fA-F]{4})[:_]([0-9a-fA-F]{4})\b")


def parse_usb_ids(text: str) -> list[str]:
    """Extract known 6022-family VID:PIDs from lsusb / PnP output."""
    found = []
    for vid, pid in _ID_RE.findall(text or ""):
        key = f"{vid.lower()}:{pid.lower()}"
        if key in KNOWN_IDS and key not in found:
            found.append(key)
    return found


def parse_sigrok_scan(text: str) -> dict:
    """Summarize `sigrok-cli --scan` output."""
    text = text or ""
    channels = None
    m = re.search(r"fx2lafw[^\n]*?(\d+)\s*channels", text, re.I)
    if m:
        channels = int(m.group(1))
    elif "fx2lafw" in text.lower() or "saleae" in text.lower():
        channels = 8  # stock fx2lafw-saleae-logic firmware
    return {
        "scope_hantek_6xxx": "hantek-6xxx" in text.lower() or "6022" in text,
        "logic_fx2lafw": "fx2lafw" in text.lower() or "saleae" in text.lower(),
        "logic_channels": channels,
    }


def infer_switch(usb_ids: list[str], scan: dict) -> str:
    if any(i in ("04b4:602a", "04b5:602a", "04b4:6022", "04b5:6022") for i in usb_ids) \
            or scan.get("scope_hantek_6xxx"):
        return "H (oscilloscope)"
    if any(i in ("0925:3881", "1d50:608d") for i in usb_ids) or scan.get("logic_fx2lafw"):
        return "P (logic analyzer)"
    return "unknown (device not seen)"


def _run(cmd: list[str], timeout: float = 20.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def diagnose(sigrok_cli: str = "sigrok-cli", backend: str = "simulator") -> dict:
    checks: dict = {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "backend": backend,
    }
    guidance: list[str] = []

    exe = shutil.which(sigrok_cli)
    checks["sigrok_cli"] = exe
    scan = {"scope_hantek_6xxx": False, "logic_fx2lafw": False, "logic_channels": None}
    if exe:
        _, ver = _run([exe, "--version"])
        checks["sigrok_version"] = ver.strip().splitlines()[:2]
        _, out = _run([exe, "--scan"], timeout=30)
        checks["sigrok_scan"] = out.strip()[:2000]
        scan = parse_sigrok_scan(out)
    else:
        guidance.append("sigrok-cli not on PATH: install sigrok "
                        "(https://sigrok.org/wiki/Downloads) for real-hardware captures, "
                        "or keep using backend=simulator for dry-runs.")

    usb_text = ""
    if sys.platform.startswith("linux") and shutil.which("lsusb"):
        _, usb_text = _run(["lsusb"])
    elif sys.platform == "win32":
        _, usb_text = _run([
            "powershell", "-NoProfile", "-Command",
            "Get-PnpDevice -PresentOnly | ForEach-Object { $_.InstanceId }"])
    usb_ids = parse_usb_ids(usb_text)
    checks["usb_ids"] = {i: KNOWN_IDS[i] for i in usb_ids}
    checks["sigrok"] = scan
    switch = infer_switch(usb_ids, scan)
    checks["switch_position"] = switch

    if switch.startswith("unknown"):
        guidance.append("6022BL not seen on USB: plug it in, check the H/P switch "
                        "(H=scope, P=logic; flip only while unplugged), and on "
                        "Windows install WinUSB via Zadig for 04B4:602A + 04B5:602A "
                        "(scope) or 1D50:608D (logic).")
    if scan.get("logic_channels") == 8:
        guidance.append("Logic analyzer reports 8 channels: replace the "
                        "fx2lafw-saleae-logic firmware in sigrok's share/sigrok-firmware "
                        "with fx2lafw-sigrok-fx2-16ch.fw (keep a backup) for all 16.")
    if backend == "simulator":
        guidance.append("Backend is simulator (synthetic signals). Use "
                        "device_connect(backend='sigrok') for the real 6022BL.")
    checks["guidance"] = guidance
    checks["ok"] = bool(exe) and not switch.startswith("unknown")
    return checks
