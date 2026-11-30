param([ValidateSet('probe','shift')][string]$Mode='probe', [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{10}$')][string]$Tag)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $repo
if(Get-Process -Name 'Probably Stolen' -ErrorAction SilentlyContinue){throw 'A game is already running; do not touch it.'}
$base='E:/SteamLibrary/steamapps/common/Probably Stolen'
$m='D:/AI-Workspace/probably-stolen-mcp'; $py="$m/.venv/Scripts/python.exe"
$root=Join-Path $repo ".local/model-native-$Tag"
$package=Join-Path $repo '.local/dsh-probably-stolen-0.8.0-alpha.8.tgz'
if(Test-Path -LiteralPath $root){throw 'Immutable QA run already exists'}
if(-not (Test-Path -LiteralPath $package)){throw 'Package missing'}
# Fail before opening the game or creating a save when the designated route is not usable.
node scripts/smoke-model.mjs 'D:/dsh/DeepSeek Harness.exe' $py "$m/config.json" $package cleanup
if($LASTEXITCODE){throw 'DeepSeek Flash preflight failed; no game was started and no save was created'}
if(Get-Process -Name 'Probably Stolen' -ErrorAction SilentlyContinue){throw 'Another game started during preflight; do not touch it.'}
Start-Process -FilePath (Join-Path $base 'Probably Stolen.exe') -WorkingDirectory $base -WindowStyle Hidden
@"
from pathlib import Path
import time
from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.named_run import verify_build
verify_build(Path('$base'),'84651b9f57b90407324205a6cc0df6b970e55057cc7095df34fd0844e0774958')
settings=Settings.load(Path('$m/config.json'))
for _ in range(120):
 try:
  h=Game(settings).client().heartbeat()
  if h.get('scene')=='EmporiumMenu' and h.get('developer_enabled') and not h.get('ready') and h.get('mod_version')=='0.17.8' and not h.get('native_dev_mode'):
   print('Idle original menu verified');break
 except (OSError,RuntimeError,TimeoutError):pass
 time.sleep(.45)
else:raise SystemExit('Idle game main menu not available; no save was created')
"@ | & $py -X utf8 -
if ($LASTEXITCODE){throw 'Menu check failed'}
& $py -I -X utf8 bridge/model_actions.py --config "$m/config.json" --root $root --game $base --name "APIbridge-test-DSH-ModelQA-$Tag" --mode $Mode --confirm-named-test
if ($LASTEXITCODE){throw 'Named QA arming failed'}
node scripts/run-model-live.mjs 'D:/dsh/DeepSeek Harness.exe' $py "$m/config.json" $package $root
exit $LASTEXITCODE
