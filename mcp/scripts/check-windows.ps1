# OpenHantek MCP - Windows setup check (read-only: installs nothing,
# changes no drivers; it only reports and orients).
$ErrorActionPreference = "Continue"

function Check($name, $cmd) {
    $found = Get-Command $cmd -ErrorAction SilentlyContinue
    if ($found) { Write-Host "[ok]   $name : $($found.Source)" }
    else { Write-Host "[MISS] $name : not on PATH" }
    return [bool]$found
}

Write-Host "== Tools =="
$hasUv = Check "uv (runs the MCP server)" "uv"
if (-not $hasUv) { Write-Host "       install: winget install astral-sh.uv" }
$hasSigrok = Check "sigrok-cli (real-hardware backend)" "sigrok-cli"
if (-not $hasSigrok) {
    Write-Host "       install from https://sigrok.org/wiki/Downloads and add to PATH"
}
Check "claude (Claude Code CLI)" "claude" | Out-Null

Write-Host ""
Write-Host "== Hantek 6022BL on USB =="
$known = @{
    "VID_04B4&PID_602A" = "scope, no firmware yet (H position) - needs WinUSB (Zadig)"
    "VID_04B5&PID_602A" = "scope, firmware loaded (H position) - needs WinUSB (Zadig)"
    "VID_0925&PID_3881" = "logic analyzer, no firmware yet (P position)"
    "VID_1D50&PID_608D" = "logic analyzer fx2lafw loaded (P position) - needs WinUSB (Zadig)"
}
$seen = $false
Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | ForEach-Object {
    foreach ($id in $known.Keys) {
        if ($_.InstanceId -like "*$id*") {
            Write-Host "[ok]   $id : $($known[$id])  [$($_.FriendlyName)]"
            $seen = $true
        }
    }
}
if (-not $seen) {
    Write-Host "[MISS] no 6022BL USB IDs seen. Plug it in; flip the H/P switch"
    Write-Host "       only while unplugged (H=oscilloscope, P=logic analyzer)."
}

Write-Host ""
Write-Host "== sigrok scan =="
if ($hasSigrok) { sigrok-cli --scan }
else { Write-Host "skipped (sigrok-cli missing)" }

Write-Host ""
Write-Host "== Next steps =="
Write-Host "1. WinUSB via Zadig (https://zadig.akeo.ie) once per ID above, if missing."
Write-Host "2. For 16 logic channels, swap fx2lafw-saleae-logic for"
Write-Host "   fx2lafw-sigrok-fx2-16ch.fw in sigrok's share\sigrok-firmware (keep a backup)."
Write-Host "3. Register in Claude Code:"
Write-Host '   claude mcp add --scope user openhantek -- uvx --from "git+https://github.com/ojaneri/OpenHantek6022#subdirectory=mcp" openhantek-mcp --backend sigrok'
Write-Host "4. Ask the agent for: doctor, device_scan, capture_image."
