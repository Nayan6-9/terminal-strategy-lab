# Runs N local matches (rust-algo as P1 vs python starter as P2) and tallies
# results. Requires java on PATH (or set $env:JDK to a JDK bin directory).
#
#   .\scripts\eval_vs_starter.ps1 5

param([int]$Games = 3)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
if ($env:JDK) { $env:Path = "$env:JDK;$env:Path" }

$wins = 0
$losses = 0
for ($i = 1; $i -le $Games; $i++) {
    Write-Host "=== game $i/$Games ==="
    $out = java -jar engine.jar work "$root\rust-algo\run.ps1" "$root\python-algo\run.ps1" 2>&1 | Out-String
    if ($out -match "Winner \(p1 perspective, 1 = p1 2 = p2\): (\d)") {
        if ($Matches[1] -eq "1") { $wins++; Write-Host "rust-algo WINS" }
        else { $losses++; Write-Host "rust-algo loses" }
    } else {
        Write-Host "no winner line found (crash?)"
    }
    # Surface the bot's per-turn stats for the last game.
    $out -split "`n" | Select-String "rust-algo: turn" | Select-Object -Last 3
}
Write-Host ""
Write-Host "=== rust-algo: $wins wins, $losses losses over $Games games ==="
