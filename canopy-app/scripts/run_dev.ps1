$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
& "$Root\backend\.venv\Scripts\python.exe" "$Root\scripts\run_dev.py"
exit $LASTEXITCODE
