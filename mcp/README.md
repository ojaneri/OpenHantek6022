# OpenHantek MCP

Generic [Model Context Protocol](https://modelcontextprotocol.io) server for
the **Hantek 6022BL** (and 6022BE): automate experiments from any MCP client
(Claude Code, Claude Desktop, Codex, Cursor, ...) and get results as
**CSV + PNG + JSON**.

- **Oscilloscope** (H position of the H/P switch): 2 channels, configure
  V/div, probe attenuation, coupling, sample rate, time/div, trigger
  (source/level/edge/mode/position), cal-output frequency; start / stop /
  single, `wait_trigger`/`force_trigger`, `autoset`; automatic measurements
  (Vpp, Vmax/min, DC, AC, RMS, frequency, period, duty cycle, rise/fall,
  phase, clipping/overrange warnings); FFT spectrum + THD; downsampled
  waveform preview as JSON; named configuration profiles.
- **Logic analyzer** (P position, 6022BL only): 16 channels up to 24 MS/s,
  channel names, multi-channel trigger pattern, pretrigger, CSV + VCD +
  waveform PNG, and pure-Python **protocol decoders** (UART, SPI, I2C,
  CAN, 1-Wire) returning transactions as JSON/CSV.
- **Experiments**: declarative step sequences (configure → capture →
  measure, repeats, parameter **sweeps**, pass/fail **asserts**) producing
  a manifest JSON and a Markdown report; **trend** capture for long runs
  (per-window statistics streamed to CSV, flat memory). Ready-made
  research templates live in `examples/experiments/`.
- **Calibration**: reads the OpenHantek `.ini` (offset/gain per channel and
  V/div), guided offset calibration, guarded EEPROM write.
- **Doctor**: one-call diagnosis (sigrok-cli, USB IDs, H/P switch
  position, logic channel count, next steps).
- **Simulator backend** (default): deterministic synthetic signals, so every
  tool can be dry-run/tested with no hardware attached.

The scope and logic modes are mutually exclusive on the hardware (it is not
an MSO): flip the H/P switch and replug USB to change mode. The 6022 has no
hardware trigger; triggering is done in software over the sample stream,
exactly like OpenHantek6022 does. Direct input range is ±5 V — mind the
probe attenuation.

## Install (Windows, the reference setup)

1. Install [uv](https://docs.astral.sh/uv/): `winget install astral-sh.uv`
2. Install [sigrok-cli](https://sigrok.org/wiki/Downloads) (real-hardware
   backend) and make sure `sigrok-cli` is on `PATH`.
3. USB drivers (WinUSB via [Zadig](https://zadig.akeo.ie)), once per USB ID:
   - Scope, H position: `04B4:602A` (before firmware) and `04B5:602A`
     (after firmware upload). If OpenHantek6022 already works, this is done.
   - Logic, P position: device appears as Saleae Logic `0925:3881`, then as
     `fx2lafw` `1D50:608D` after firmware upload — install WinUSB for that ID.
   - For all **16** logic channels, replace the `fx2lafw-saleae-logic`
     firmware file in sigrok's `share/sigrok-firmware` with
     `fx2lafw-sigrok-fx2-16ch.fw` (keep a backup). Without this you get 8.
4. Register with Claude Code (user scope, all projects):

   ```powershell
   claude mcp add --scope user openhantek -- uvx --from "git+https://github.com/ojaneri/OpenHantek6022#subdirectory=mcp" openhantek-mcp --backend sigrok --capture-dir C:\Users\<you>\captures
   ```

   Or commit `examples/claude-code.mcp.json` as `.mcp.json` in a project.
   Any other MCP client takes the same `command`/`args` stdio shape.
   For a dry-run without hardware, drop `--backend sigrok` (simulator).

Verify: `claude mcp list`, then ask the agent for `doctor`,
`device_status`, a `capture`, and `capture_image`. On Windows,
`scripts/check-windows.ps1` runs the same checks read-only from
PowerShell (installs nothing, changes no drivers).

## Tools

| Area | Tools |
|---|---|
| Device | `device_status`, `device_connect`, `device_disconnect`, `device_scan`, `doctor` |
| Config | `get_config`, `set_channel`, `set_timebase`, `set_trigger`, `set_cal_output`, `set_logic`, `profile_save`, `profile_load`, `profile_list` |
| Acquisition | `acquisition_start`, `acquisition_stop`, `acquisition_single`, `wait_trigger`, `force_trigger`, `autoset` |
| Results | `capture`, `capture_image` (PNG inline), `measure`, `spectrum`, `spectrum_image` (PNG inline), `get_waveform_preview`, `list_captures`, `decode`, `set_theme` |
| Automation | `experiment_run` (steps/sweep/assert → manifest + Markdown report), `trend_capture` |
| Calibration | `calibration_status`, `calibration_load`, `calibrate_offset`, `write_eeprom` (guarded) |

Each capture writes `captures/<timestamp>-<kind>[-label]/` containing
`waveform.csv` (`time_s,ch1_v,ch2_v`) or `logic.csv` (`time_s,d0,...`)
plus `logic.vcd`, `screen.png`, and `capture.json` (full config +
measurements + file paths).

Backends: `simulator` (default), `sigrok` (sigrok-cli: `hantek-6xxx`
scope with per-channel `vdiv`, `fx2lafw` logic with `captureratio`
pretrigger), and `hantek6022` (direct USB via libusb:
`pip install 'openhantek-mcp[usb]'`, Windows also needs libusb-1.0.dll +
WinUSB; firmware `.hex` from the OpenHantek6022 tree or
`$OPENHANTEK_MCP_FIRMWARE`).

Environment: `OPENHANTEK_MCP_BACKEND`, `OPENHANTEK_MCP_CAPTURE_DIR`,
`OPENHANTEK_MCP_SIGROK_CLI`. Transport: stdio by default;
`--transport streamable-http --host 127.0.0.1 --port 8765` for network use
(bind beyond localhost only behind your own auth/VPN).

## Status / honest validation notes

Implemented and tested **without hardware** (simulator, fake USB
transport, mocked sigrok-cli; CI on Linux + Windows): all 35 tools,
config validation, capture CSV/PNG/JSON/VCD, measurements, spectrum,
autoset/wait/force trigger, profiles, doctor parsers, protocol
decoders on synthetic signals, experiment sweep/assert/report, trend,
calibration `.ini` parse/write and count→volt conversion (grounded in
the upstream C++ source), USB control protocol encoding, sigrok command
building and CSV parsing.

**Not yet validated on real hardware** (needs a 6022BL on the bench):
sigrok scope/logic captures end-to-end (exact `vdiv` values accepted by
`hantek-6xxx`, CSV layout of the installed sigrok-cli), direct USB
backend (firmware upload + re-enumeration, bulk streaming rates,
calibration against OpenHantek6022 on the same signal), EEPROM write,
16-channel fx2lafw firmware swap, and every experiment template in
`examples/experiments/` (plausible limits, edit before trusting).

## Develop

```bash
cd mcp
python -m unittest discover -s tests -v   # simulator + mocks, no hardware
python scripts/smoke_stdio.py             # MCP stdio smoke (needs mcp SDK)
uv run openhantek-mcp --backend simulator # stdio server
```

GPL-3.0-or-later, same as OpenHantek6022.

## Render themes

All PNG renders (scope, logic, spectrum) accept `theme=`: `dark`
(default), `light` (paper/printing), `classic` (analog phosphor),
`mono` (B/W publication), `midnight`. Per call:
`capture_image theme=light`, `spectrum_image theme=mono`; session
default via `set_theme` or `$OPENHANTEK_MCP_THEME`. Samples generated
from the simulator live in `docs/themes/` (dark.png, light.png,
classic.png, mono.png, midnight.png). The `spectrum` tool writes
`spectrum-<channel>.csv` and `spectrum-<channel>.png` (log-frequency,
dB relative to the marked dominant peak).
