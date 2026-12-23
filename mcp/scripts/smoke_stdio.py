#!/usr/bin/env python3
"""Smoke-test the MCP server over stdio: initialize + tools/list.

Exits non-zero unless the server answers and exposes the expected tools.
Used by CI; also handy after installing on a new machine.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

EXPECTED = {"device_status", "capture", "capture_image", "measure",
            "autoset", "wait_trigger", "decode", "doctor",
            "calibration_status", "experiment_run", "trend_capture"}


def main() -> int:
    env = dict(os.environ)
    src = Path(__file__).resolve().parents[1] / "src"
    env["PYTHONPATH"] = str(src) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.Popen(
        [sys.executable, "-m", "openhantek_mcp", "--backend", "simulator"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    out, _ = proc.communicate(
        "\n".join(json.dumps(r) for r in requests) + "\n", timeout=60)
    tools = set()
    for line in out.splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("id") == 2:
            tools = {t["name"] for t in msg["result"]["tools"]}
    missing = EXPECTED - tools
    print(f"tools exposed: {len(tools)}")
    if missing:
        print(f"MISSING tools: {sorted(missing)}", file=sys.stderr)
        return 1
    print("smoke ok:", ", ".join(sorted(tools)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
