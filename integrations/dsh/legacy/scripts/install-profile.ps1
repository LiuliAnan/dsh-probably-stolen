[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][string]$Dsh,
  [Parameter(Mandatory=$true)][string]$Python,
  [Parameter(Mandatory=$true)][string]$Config,
  [string]$DshHome = (Join-Path $HOME '.dsh-water-0.7.13'),
  [switch]$UpdateBackend
)
$ErrorActionPreference='Stop'
$Dsh=(Resolve-Path -LiteralPath $Dsh).Path
# Desktop EXE must run its packaged CLI without launching a second Electron UI.
$asar=Join-Path (Split-Path -Parent $Dsh) 'resources/app.asar'
$isDesktop=([IO.Path]::GetFileName($Dsh) -eq 'DeepSeek Harness.exe') -and (Test-Path -LiteralPath $asar -PathType Leaf)
function Invoke-DshCli {
  if (-not $isDesktop) { & $Dsh @args; return }
  $oldRunAsNode=$env:ELECTRON_RUN_AS_NODE
  try {
    $env:ELECTRON_RUN_AS_NODE='1'
    $desktopCli=Join-Path $asar 'dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js'
    # Windows PowerShell can return before a GUI-subsystem EXE exits. Wait via
    # Node (already needed for npm) and propagate the real CLI return code.
    $runner='const [exe,cli,...args]=process.argv.slice(2);const r=require("node:child_process").spawnSync(exe,["--expose-internals",cli,...args],{stdio:"inherit",windowsHide:true});if(r.error)console.error(r.error);process.exitCode=r.status??1;'
    $runner | & node - $Dsh $desktopCli @args
  } finally { $env:ELECTRON_RUN_AS_NODE=$oldRunAsNode }
}
$Python=(Resolve-Path -LiteralPath $Python).Path
$Config=(Resolve-Path -LiteralPath $Config).Path
$homeDir=[IO.Path]::GetFullPath($DshHome).TrimEnd('\','/')
$defaultHome=[IO.Path]::GetFullPath((Join-Path $HOME '.dsh')).TrimEnd('\','/')
if ($homeDir -eq $defaultHome -or $homeDir.StartsWith($defaultHome + '\',[StringComparison]::OrdinalIgnoreCase)) {
  throw '请用独立 DSH_HOME，不要把新版装进旧默认 DSH_HOME。'
}
$profile=Join-Path $homeDir 'profiles/pawnshop/package.json'
$backend=Join-Path $homeDir 'pawnshop/backend.json'
if ((Test-Path -LiteralPath $backend) -and -not $UpdateBackend) {
  $existing=Get-Content -LiteralPath $backend -Raw | ConvertFrom-Json
  if ($existing.python -ne $Python -or $existing.config -ne $Config) {throw '现有 backend.json 指向其他路径；如需替换请显式加 -UpdateBackend。'}
}
& $Python -I -c 'import pawnshop_mcp.bridge, pawnshop_mcp.knowledge, pawnshop_mcp.named_run, pawnshop_mcp.water_route; from pawnshop_mcp.shift import Shift; assert callable(Shift.service_customer_interlude) and callable(Shift.may_finish_dialogue_visit)'
if($LASTEXITCODE){throw 'Python 环境未安装兼容的 probably-stolen-mcp。'}
$oldDshHome=$env:DSH_HOME
try {
  $env:DSH_HOME=$homeDir
  if (-not (Test-Path -LiteralPath $profile)) {
    Invoke-DshCli --profile pawnshop --from-default-profile web --dump-config | Out-Null
    if($LASTEXITCODE -or -not (Test-Path -LiteralPath $profile)){throw '无法创建独立 pawnshop Web profile。'}
  }
  $root=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
  $dist=Join-Path $root '.local'
  New-Item -ItemType Directory -Path $dist -Force | Out-Null
  Push-Location $root
  try {
    $packed=(& npm.cmd pack --pack-destination $dist --json | Out-String)
    if($LASTEXITCODE){throw 'npm pack failed'}
    $file=($packed | ConvertFrom-Json)[0].filename
    if(-not $file -or [IO.Path]::GetFileName($file) -ne $file){throw 'npm pack returned invalid path'}
    # pnpm can reuse its cached file: package when a .tgz is rebuilt at
    # the same path/version. Keep each tested archive at an immutable path.
    $archive=Join-Path $dist $file
    $digest=(Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    $frozenDir=Join-Path (Join-Path $dist 'packages') $digest
    $frozen=Join-Path $frozenDir $file
    New-Item -ItemType Directory -Path $frozenDir -Force | Out-Null
    if (-not (Test-Path -LiteralPath $frozen)) { Copy-Item -LiteralPath $archive -Destination $frozen }
    if((Get-FileHash -LiteralPath $frozen -Algorithm SHA256).Hash -ne $digest){throw 'Immutable archive hash mismatch'}
    Invoke-DshCli plugin --profile pawnshop add --save-exact $frozen
    if($LASTEXITCODE){throw 'DSH plugin installation failed'}
    $installed=Join-Path (Split-Path -Parent $profile) 'node_modules/dsh-probably-stolen'
    foreach($part in @('package.json','src/index.js','src/backend.js','src/store.js','client/index.js',
        'bridge/shopkeeper.py','bridge/keeper_route.py','bridge/guest_flow.py','bridge/field_policy.py','bridge/field_knowledge.py','bridge/water_diagnostics.py','bridge/late_water_commerce.py','bridge/water_blend_bench.py',
        'bridge/observe.py','reference/water-field.json','reference/operating-policy.json','reference/system.md','src/policy.js','bridge/operating_policy.py','skills/pawnshop/SKILL.md','README.md')){
      if((Get-FileHash -LiteralPath (Join-Path $installed $part)).Hash -ne (Get-FileHash -LiteralPath (Join-Path $root $part)).Hash){
        throw "Installed content does not match the package source: $part"
      }
    }
  } finally {Pop-Location}
  New-Item -ItemType Directory -Path (Split-Path -Parent $backend) -Force | Out-Null
  [IO.File]::WriteAllText($backend,(@{python=$Python;config=$Config} | ConvertTo-Json),[Text.UTF8Encoding]::new($false))
  Write-Output "Profile: pawnshop (Web, isolated DSH_HOME: $homeDir)"
  Write-Output "Backend: $backend"
  Write-Output 'No game save was created or armed.'
} finally { $env:DSH_HOME=$oldDshHome }
