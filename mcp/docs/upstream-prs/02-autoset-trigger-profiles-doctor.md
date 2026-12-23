# MCP: autoset, wait/force trigger, preview, clipping, profiles, doctor

- Branch: `ojaneri:pr/mcp-2-autoset-trigger-profiles-doctor`
- Base: `OpenHantek/OpenHantek6022:main` (stacked: open only after the previous PR merges)
- Commits: 4956a45

Stacked on PR 1. Adds `autoset` (V/div ~70% of screen, trigger at 50%
Vpp, sample rate ~5 periods), `wait_trigger` with timeout, `force_trigger`,
downsampled `get_waveform_preview`, clipping/overrange detection in
measurements, named configuration profiles, and a read-only `doctor`
diagnosis (sigrok-cli, USB IDs, inferred H/P switch position, guidance).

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
