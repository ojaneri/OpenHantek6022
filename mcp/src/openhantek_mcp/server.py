"""Generic MCP server (stdio by default; streamable-http optional).

Works with any MCP client -- Claude Code, Claude Desktop, Codex, Cursor...
Tools are deliberately small and composable so an agent can drive a whole
experiment: connect -> configure -> start/single -> capture -> measure.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

try:  # mcp >= 2 renamed FastMCP -> MCPServer
    from mcp.server.mcpserver import Image, MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server, Image  # type: ignore

from .device import DeviceManager, manager_from_env

mcp = _Server(
    "openhantek",
    instructions=(
        "Control a Hantek 6022BL USB oscilloscope (H position of the H/P switch) "
        "and its 16-channel logic analyzer (P position). Typical flow: "
        "device_status -> get_config -> set_channel/set_timebase/set_trigger -> "
        "acquisition_start or acquisition_single -> capture (CSV+PNG+JSON) -> "
        "measure/spectrum. The two modes are mutually exclusive on the hardware; "
        "the user must flip the H/P switch and replug between scope and logic. "
        "Direct input range is +-5 V; account for probe attenuation. "
        "backend=simulator is a safe dry-run with synthetic signals."
    ),
)
dev: DeviceManager = manager_from_env()


def _json(obj) -> str:
    return json.dumps(obj, indent=2, default=str)


# -- device -------------------------------------------------------------
@mcp.tool()
def device_status() -> str:
    """Backend, connection, acquisition state, capture dir, last capture."""
    return _json(dev.status())


@mcp.tool()
def device_connect(backend: str = "") -> str:
    """Connect. backend: simulator (dry-run), sigrok (real 6022BL via
    sigrok-cli), hantek6022 (direct USB scope, libusb; not yet validated
    on real hardware)."""
    return _json(dev.connect(backend or None))


@mcp.tool()
def device_disconnect() -> str:
    """Stop acquisition and disconnect."""
    return _json(dev.disconnect())


@mcp.tool()
def device_scan() -> str:
    """Ask sigrok-cli which devices it sees (diagnoses switch/driver issues)."""
    return _json(dev.sigrok_scan())


# -- configuration --------------------------------------------------------
@mcp.tool()
def get_config() -> str:
    """Full current scope + logic configuration and acquisition state."""
    return _json(dev.get_config())


@mcp.tool()
def set_channel(channel: str, enabled: bool | None = None,
                volts_per_div: float | None = None,
                probe_attenuation: float | None = None,
                coupling: str | None = None, offset_v: float | None = None) -> str:
    """Configure ch1/ch2: enable, V/div (0.02..5), probe 1/10/100, dc/ac
    coupling (ac needs the HW mod), display offset in volts."""
    kw = {k: v for k, v in locals().items() if k != "channel" and v is not None}
    return _json(dev.set_channel(channel, **kw))


@mcp.tool()
def set_timebase(sample_rate: int | None = None, record_length: int | None = None,
                 time_per_div: float | None = None) -> str:
    """Sample rate (100..30,000,000 S/s; >15 MS/s is CH1-only), samples per
    record, and time/div (10 ns..10 s) used for display."""
    kw = {k: v for k, v in locals().items() if v is not None}
    return _json(dev.set_scope(**kw))


@mcp.tool()
def set_trigger(source: str | None = None, level_v: float | None = None,
                edge: str | None = None, mode: str | None = None,
                position: float | None = None, filter: str | None = None) -> str:
    """Trigger: source ch1/ch2, level in volts, edge rising/falling, mode
    auto/normal/single/roll, position 0..1 (fraction of record pre-trigger),
    filter hf/normal/lf. Triggering is done in software (no HW trigger)."""
    kw = {k: v for k, v in locals().items() if v is not None}
    return _json(dev.set_trigger(**kw))


@mcp.tool()
def set_cal_output(frequency_hz: float) -> str:
    """Calibration square-wave output frequency, 32 Hz..100 kHz
    (0/2 V; handy as a poor-man's signal generator / self-test)."""
    return _json(dev.set_scope(cal_output_hz=frequency_hz))


@mcp.tool()
def set_logic(sample_rate: int | None = None, channels: list[int] | None = None,
              record_length: int | None = None, trigger_channel: int | None = None,
              trigger_edge: str | None = None,
              pretrigger_fraction: float | None = None,
              channel_names: dict | None = None,
              trigger_pattern: dict | None = None) -> str:
    """Logic analyzer config: sample rate up to 24 MS/s, channels subset of
    0..15, record length, trigger channel/edge or multi-channel
    trigger_pattern ({"0":"rising","1":"high"}), pretrigger fraction, and
    channel_names ({"0":"TX","1":"RX"})."""
    kw = {k: v for k, v in locals().items() if v is not None}
    return _json(dev.set_logic(**kw))


# -- acquisition ----------------------------------------------------------
@mcp.tool()
def acquisition_start() -> str:
    """Start continuous acquisition (captures then return fresh records)."""
    return _json(dev.start())


@mcp.tool()
def acquisition_stop() -> str:
    """Stop acquisition."""
    return _json(dev.stop())


@mcp.tool()
def acquisition_single(label: str = "") -> str:
    """Arm single-shot, capture one triggered record (CSV+PNG+JSON), stop."""
    return _json(dev.single() if not label else _single_label(label))


def _single_label(label: str) -> dict:
    dev.state = "single_armed"
    result = dev.capture(kind="scope", label=label)
    dev.state = "stopped"
    return result


@mcp.tool()
def capture(kind: str = "scope", label: str = "", theme: str = "") -> str:
    """Capture one record now. kind=scope|logic. Writes waveform.csv /
    logic.csv, screen.png and capture.json under the capture dir; returns
    config, measurements and file paths. theme: dark (default), light,
    classic, mono, midnight."""
    return _json(dev.capture(kind=kind, label=label, theme=theme))


@mcp.tool()
def capture_image(kind: str = "scope", label: str = "", theme: str = ""):
    """Capture and return the screen image inline (plus the JSON summary),
    so the agent can literally see the waveform. theme: dark (default),
    light, classic, mono, midnight."""
    result = dev.capture(kind=kind, label=label, theme=theme)
    return [_json(result), Image(path=result["files"]["png"])]


@mcp.tool()
def measure() -> str:
    """Automatic measurements of the last capture (Vpp, Vmax/min, DC, AC,
    RMS, frequency, period, duty cycle, rise/fall, CH2-vs-CH1 phase).
    Captures first if there is no capture or acquisition is running."""
    return _json(dev.measure())


@mcp.tool()
def spectrum(channel: str = "ch1", theme: str = "") -> str:
    """FFT of the last capture: dominant frequency/amplitude, THD, a
    spectrum CSV (frequency_hz, amplitude_v) and spectrum-<channel>.png
    (log-frequency, dB, peak marked). theme as in capture."""
    return _json(dev.spectrum(channel, theme=theme))


@mcp.tool()
def spectrum_image(channel: str = "ch1", theme: str = ""):
    """FFT spectrum PNG returned inline (plus the JSON summary)."""
    result = dev.spectrum(channel, theme=theme)
    return [_json(result), Image(path=result["png"])]


@mcp.tool()
def set_theme(theme: str) -> str:
    """Set the session default render theme: dark (default), light,
    classic, mono, midnight. Per-call theme= overrides it."""
    return _json(dev.set_theme(theme))


@mcp.tool()
def list_captures(limit: int = 20) -> str:
    """Most recent captures with their file paths."""
    return _json(dev.list_captures(limit))


@mcp.tool()
def experiment_run(steps_json: str, label: str = "experiment") -> str:
    """Run a declarative experiment and return its manifest.
    steps_json is a JSON list, e.g.
    [{"set_trigger":{"level_v":0.5,"mode":"single"}},
     {"capture":{"kind":"scope","label":"before"}},
     {"set_cal_output":10000}, ...] -- supported steps: set_scope,
    set_channel, set_trigger, set_logic, capture, measure, wait_s,
    start, stop, autoset, trend, {"repeat":n,"steps":[...]},
    {"sweep":{"parameter":"cal_output_hz","values":[100,1000],
    "steps":[...]}}, and {"assert":{"measurement":"ch1.frequency_hz",
    "approx":1000,"tol":50}} (or min/max/equals). Returns the manifest
    with per-assert pass/fail and a Markdown report path."""
    steps = json.loads(steps_json)
    # allow the friendlier set_cal_output step name
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict) and "set_cal_output" in step:
            step["set_scope"] = {"cal_output_hz": step.pop("set_cal_output")}
    return _json(dev.experiment_run(steps, label=label))


@mcp.tool()
def autoset() -> str:
    """Fit V/div (~70% of screen), trigger level (50% of Vpp) and sample
    rate (~5 periods per record) to the signal currently present."""
    return _json(dev.autoset())


@mcp.tool()
def wait_trigger(timeout_s: float = 10.0, label: str = "") -> str:
    """Wait for the trigger condition (source/level/edge from set_trigger),
    then capture. Returns triggered=false on timeout, capturing nothing."""
    return _json(dev.wait_trigger(timeout_s=timeout_s, label=label))


@mcp.tool()
def force_trigger(label: str = "") -> str:
    """Capture immediately, regardless of the trigger condition."""
    return _json(dev.force_trigger(label=label))


@mcp.tool()
def get_waveform_preview(points: int = 200, kind: str = "scope") -> str:
    """Downsampled waveform (<=points, peak-preserving) as JSON lists, so
    the agent can inspect the signal without the full CSV or the image."""
    return _json(dev.waveform_preview(points=points, kind=kind))


@mcp.tool()
def profile_save(name: str) -> str:
    """Save the current scope+logic configuration under a name."""
    return _json(dev.profile_save(name))


@mcp.tool()
def profile_load(name: str) -> str:
    """Load a named configuration profile saved with profile_save."""
    return _json(dev.profile_load(name))


@mcp.tool()
def profile_list() -> str:
    """List saved configuration profiles."""
    return _json(dev.profile_list())


@mcp.tool()
def doctor() -> str:
    """Diagnose the setup: sigrok-cli presence/version, USB IDs seen,
    inferred H/P switch position, logic channel count, and next steps."""
    return _json(dev.doctor())



@mcp.tool()
def trend_capture(duration_s: float = 60.0, window_s: float = 1.0,
                  label: str = "trend") -> str:
    """Long acquisition as per-window statistics (min/max/mean/RMS/Vpp/
    frequency) streamed to CSV; flat memory for long experiments."""
    return _json(dev.trend_capture(duration_s=duration_s, window_s=window_s,
                                   label=label))



@mcp.tool()
def decode(protocol: str, mapping_json: str, params_json: str = "{}") -> str:
    """Decode uart/spi/i2c/can/onewire from the last logic capture.
    mapping_json maps signal roles to channel numbers, e.g. uart
    {"tx":0}, spi {"clk":0,"mosi":1,"miso":2,"cs":3}, i2c
    {"scl":0,"sda":1}. params_json e.g. {"baud":115200} or {"mode":0}.
    Returns transactions and writes decode-<protocol>.json/.csv."""
    return _json(dev.decode(protocol, json.loads(mapping_json),
                            json.loads(params_json)))



@mcp.tool()
def calibration_status() -> str:
    """Loaded calibration (offset/gain per channel and V/div) and whether
    an OpenHantek calibration .ini was found in the default location."""
    return _json(dev.calibration_status())


@mcp.tool()
def calibration_load(path: str = "") -> str:
    """Load an OpenHantek calibration .ini (default: auto-detect in
    %APPDATA%\\OpenHantek or ~/.config/OpenHantek)."""
    return _json(dev.calibration_load(path))


@mcp.tool()
def calibrate_offset(inputs_shorted: bool = False,
                     write_ini_file: bool = False) -> str:
    """Guided offset calibration at every V/div step. Requires both
    inputs shorted (inputs_shorted=true). Writes the .ini only when
    write_ini_file=true; never touches EEPROM."""
    return _json(dev.calibrate_offset(inputs_shorted=inputs_shorted,
                                      write_ini_file=write_ini_file))


@mcp.tool()
def write_eeprom(confirm: str = "") -> str:
    """Write calibration to the scope EEPROM (USB backend only).
    Guarded: requires confirm='WRITE_EEPROM'."""
    return _json(dev.write_eeprom(confirm=confirm))



def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="openhantek-mcp")
    parser.add_argument("--transport", default="stdio",
                        choices=["stdio", "streamable-http", "sse"],
                        help="stdio (default, Claude Code etc.) or streamable-http")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--backend", default="",
                        help="simulator | sigrok (default: env or simulator)")
    parser.add_argument("--capture-dir", default="",
                        help="where captures are written (default: ./captures)")
    args = parser.parse_args(argv)
    global dev
    if args.backend or args.capture_dir:
        dev = DeviceManager(
            backend=args.backend or dev.backend,
            capture_dir=args.capture_dir or dev.capture_dir,
            sigrok_cli=dev.sigrok_cli)
    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport=args.transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
