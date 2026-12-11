<#
  Developer workstation setup on Windows 10/11. NOT the server installer (servers run Ubuntu: install.sh / release-install.sh).
  Needs: Docker Desktop with the WSL 2 backend, and Git for Windows. The whole application runs in Linux containers; nothing from the
  Ubuntu tooling (apt packages, *.sh installers, debs/) is needed on Windows.
    .\scripts\windows\dev-setup.ps1            check, prepare and start
    .\scripts\windows\dev-setup.ps1 -Check     only report what is missing
    .\scripts\windows\dev-setup.ps1 -NoUp      prepare but do not start
  Shell scripts (bootstrap-secrets.sh ...) are run inside WSL or Git Bash when needed.
#>
param([switch]$Check, [switch]$NoUp)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..\..')
$missing = $false
function Ok($m) { Write-Host "  [ok] $m" -ForegroundColor Green }
function Bad($m) { Write-Host "  [missing] $m" -ForegroundColor Red; $script:missing = $true }

Write-Host 'Host prerequisites'
if (Get-Command git -ErrorAction SilentlyContinue) { Ok (git --version) } else { Bad 'Git for Windows (https://git-scm.com/download/win)' }
if (Get-Command docker -ErrorAction SilentlyContinue) {
  Ok ("docker " + (docker version --format '{{.Client.Version}}' 2>$null))
  docker compose version *> $null; if ($LASTEXITCODE -eq 0) { Ok 'docker compose v2' } else { Bad 'Docker Compose v2 (update Docker Desktop)' }
  docker info *> $null; if ($LASTEXITCODE -eq 0) { Ok 'docker daemon reachable' } else { Bad 'Docker Desktop is not running' }
} else { Bad 'Docker Desktop with the WSL 2 backend (https://www.docker.com/products/docker-desktop/)' }
if (Get-Command node -ErrorAction SilentlyContinue) { Ok ("node " + (node -v) + " (optional)") } else { Write-Host '  - node 22 not found (optional: frontend work outside Docker)' }
# line endings: shell scripts copied into Linux images must keep LF
$eol = git config --get core.autocrlf
if ($eol -eq 'true') { Write-Host '  ! core.autocrlf=true: .gitattributes keeps *.sh as LF, but re-clone if scripts fail with "\r: command not found"' -ForegroundColor Yellow }
if ($Check) { exit [int]$missing }
if ($missing) { Write-Host 'Install what is missing and run this again.'; exit 1 }

Write-Host 'Configuration'
if (-not (Test-Path docker\.env)) { Copy-Item docker\.env.example docker\.env; Ok 'docker\.env created' }
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env; Ok 'backend\.env created' }
$bash = (Get-Command bash -ErrorAction SilentlyContinue)
if ($bash) { Push-Location docker; bash ./bootstrap-secrets.sh | Out-Null; Pop-Location; Ok 'secrets generated' }
else { Write-Host '  ! run docker/bootstrap-secrets.sh once from WSL or Git Bash to generate secrets' -ForegroundColor Yellow }
if ($NoUp) { exit 0 }
Write-Host 'Starting the stack (first build takes a few minutes)'
Push-Location docker; docker compose up -d --build; Pop-Location
Write-Host 'Open https://localhost (self-signed certificate on first run).'
