# Add OpenHantek MCP server (mcp/): scope + logic capture to CSV/PNG/JSON

- Branch: `ojaneri:pr/mcp-1-server-skeleton`
- Base: `OpenHantek/OpenHantek6022:main` (stacked: open only after the previous PR merges)
- Commits: fe597f9 + 9bc6708

Adds a generic Model Context Protocol server under `mcp/` so AI agents
(Claude Code, Claude Desktop, Codex, Cursor, ...) can drive a 6022BE/BL:
validated channel/timebase/trigger/logic configuration, start/stop/single,
capture to CSV + screen PNG + JSON, automatic measurements, FFT spectrum,
declarative experiment runner, simulator backend for dry-runs and a
sigrok-cli backend (`hantek-6xxx` scope / `fx2lafw` logic) for real
hardware. Python, stdio transport, GPL-3.0-or-later like the project.
Nothing outside `mcp/` is touched.

This is PR 1 of a small stacked series; later PRs add autoset/trigger
waiting, decoders, direct USB + calibration, CI/templates/themes.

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
