# MCP: CI, Windows check script, experiment templates, render themes, spectrum PNG

- Branch: `ojaneri:pr/mcp-5-ci-templates-themes`
- Base: `OpenHantek/OpenHantek6022:main` (stacked: open only after the previous PR merges)
- Commits: c7ffc39 + 8d8b37f + 854dd3a

Stacked on PR 4. GitHub Actions CI (Linux+Windows, tests + stdio
smoke), read-only Windows setup-check PowerShell script, mocked-sigrok
tests, 20 electrical-engineering experiment templates under
`mcp/examples/experiments/`, render themes (dark default, light,
classic, mono, midnight; samples in `mcp/docs/themes/`) and spectrum
PNG (log-frequency, dB, peak marked) with an inline-image tool.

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
