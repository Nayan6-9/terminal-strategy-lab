# Builds a clean submission zip of rust-algo, excluding build artifacts.
# The platform has a 100MB submission limit; rust-algo/target/ alone can
# exceed it after a few builds. Source + embedded weights stay well under.
#
#   .\scripts\package_rust_algo.ps1   ->  dist\rust-algo.zip

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$src = Join-Path $root "rust-algo"
$staging = Join-Path $env:TEMP "rust-algo-package"
$distDir = Join-Path $root "dist"
$out = Join-Path $distDir "rust-algo.zip"

if (Test-Path $staging) { Remove-Item -Recurse -Force $staging }
New-Item -ItemType Directory -Force $staging | Out-Null
New-Item -ItemType Directory -Force $distDir | Out-Null

# Copy everything except target/ (build artifacts).
robocopy $src $staging /E /XD target | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with $LASTEXITCODE" }

if (Test-Path $out) { Remove-Item -Force $out }
Compress-Archive -Path "$staging\*" -DestinationPath $out
Remove-Item -Recurse -Force $staging

$size = (Get-Item $out).Length
"packaged $out ({0:N2} MB of 100 MB limit)" -f ($size / 1MB)
if ($size -gt 90MB) { Write-Warning "approaching the 100MB submission limit!" }
exit 0
