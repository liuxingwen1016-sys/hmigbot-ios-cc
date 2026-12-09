#Requires -Version 5.1
param(
    [Alias('Project')][string]$Target = (Get-Location).Path,
    [Alias('IosPath')][string]$Ios = '',
    [ValidateSet('native','arch','1to1')][string]$MigrationHost = 'native',
    [ValidateSet('project','user')][string]$Scope = 'project',
    [ValidateSet('zh','en')][string]$Lang = 'zh',
    [string]$CodexDir = '',
    [switch]$AdoptExisting
)

$ErrorActionPreference = 'Stop'
$python = $null
foreach ($candidate in @('python', 'python3')) {
    $command = Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue
    if ($command) {
        try { & $command.Source -c 'import sys; raise SystemExit(sys.version_info < (3, 10))' 2>$null } catch { continue }
        if ($LASTEXITCODE -eq 0) { $python = $command.Source; break }
    }
}
if (-not $python) { throw 'Python 3.10 or newer is required to install this package' }

$installArgs = @('-B', '-X', 'utf8', (Join-Path $PSScriptRoot 'codex-adapter/scripts/install.py'),
    '--project', $Target, '--lang', $Lang, '--migration-host', $MigrationHost, '--scope', $Scope)
if ($Ios) { $installArgs += @('--ios', $Ios) }
if ($CodexDir) { $installArgs += @('--codex-dir', $CodexDir) }
if ($AdoptExisting) { $installArgs += @('--adopt-existing') }
& $python @installArgs
exit $LASTEXITCODE
