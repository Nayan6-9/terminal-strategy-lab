$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
python "$dir/algo_strategy.py"
