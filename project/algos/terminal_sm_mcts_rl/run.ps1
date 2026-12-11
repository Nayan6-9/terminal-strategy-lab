$scriptPath = Split-Path -parent $PSCommandPath
$algoPath = "$scriptPath\algo_strategy.py"

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -u $algoPath
} else {
    & python -u $algoPath
}
