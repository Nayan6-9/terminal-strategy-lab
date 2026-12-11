# Entry point for local testing on Windows (scripts/run_match.ps1 invokes this).
# Builds the bot on first run, then runs it. Build output goes to stderr --
# stdout is reserved for the game protocol.
Set-Location $PSScriptRoot
$bin = "target\release\algo.exe"
if (-not (Test-Path $bin)) {
    cargo build --release | Out-Null
}
& ".\$bin"
