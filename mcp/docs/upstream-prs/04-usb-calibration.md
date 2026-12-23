# MCP: direct USB backend, OpenHantek calibration .ini, robust sigrok I/O

- Branch: `ojaneri:pr/mcp-4-usb-calibration`
- Base: `OpenHantek/OpenHantek6022:main` (stacked: open only after the previous PR merges)
- Commits: d6b2add

Stacked on PR 3. Direct libusb scope backend (control codes and
conversion grounded in this repo's C++ source: 0xE0-0xE6, bulk 0x86,
voltageScale table, EZ-USB firmware upload from the bundled .hex),
OpenHantek calibration `.ini` read/write + guided offset calibration +
guarded EEPROM write, and robust sigrok I/O (per-channel-group `vdiv`,
`captureratio` pretrigger, comment/header-tolerant CSV parsing).
Transport is injectable; tests use a fake transport.

## Testing
- Unit tests (simulator + mocks, no hardware): `cd mcp && python -m unittest discover -s tests`
- MCP stdio smoke: `python mcp/scripts/smoke_stdio.py` (needs the `mcp` SDK)
- CI: `.github/workflows/mcp-ci.yml` (Linux + Windows) runs both on `mcp/**` changes.

## Not validated on real hardware
No 6022BL was available while writing this: sigrok captures end-to-end,
direct-USB firmware upload/streaming, EEPROM write and the experiment
templates still need bench validation. The README states this plainly.

## Authorship disclosure
Written with AI assistance (Muse), reviewed and directed by the fork
owner. No changes to the existing C++/Qt application.
