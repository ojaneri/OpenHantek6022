# MCP: experiment sweep/asserts/report, trend, protocol decoders, VCD

- Branch: `ojaneri:pr/mcp-3-experiments-decoders`
- Base: `OpenHantek/OpenHantek6022:main` (stacked: open only after the previous PR merges)
- Commits: d06d601 + f16e517

Stacked on PR 2. Experiment runner gains parameter sweeps, pass/fail
asserts and a Markdown report; `trend_capture` streams per-window
statistics for long runs. Logic side gains channel names, multi-channel
trigger pattern, VCD export and pure-Python UART/SPI/I2C/CAN/1-Wire
decoders (transactions as JSON/CSV), tested on synthetic signals.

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
