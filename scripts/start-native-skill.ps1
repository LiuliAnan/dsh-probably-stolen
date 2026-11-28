[CmdletBinding()]
param(
    [Parameter(Mandatory)] [switch]$ConfirmNamedTest,
    [ValidateRange(1, 7)] [int]$Days = 1,
    [string]$Harness = 'D:/dsh/DeepSeek Harness.exe',
    [string]$Python = 'D:/AI-Workspace/probably-stolen-mcp/.venv/Scripts/python.exe',
    [string]$Config = 'D:/AI-Workspace/probably-stolen-mcp/config.json',
    [string]$Game = 'E:/SteamLibrary/steamapps/common/Probably Stolen'
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmNamedTest) { throw 'Explicit named QA authorization is required.' }
$exe = Join-Path $Game 'Probably Stolen.exe'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Game executable not found.' }
if (-not (Get-Process 'Probably Stolen' -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $exe -WorkingDirectory $Game -WindowStyle Hidden
}
# The launcher first waits for the APIbridge heartbeat with a read-only main-menu check.
# arm-new validates the original game's main menu and creates a new named slot.
# Do not switch existing saves, restart a non-menu game or silently reuse a grant.
$launcher = Join-Path $PSScriptRoot 'live-native-skill.mjs'
& node $launcher $Harness $Python $Config $Game --confirm-named-test "--days=$Days" --focus-business-cycle
exit $LASTEXITCODE
