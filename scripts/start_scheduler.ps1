# Start the background queue scheduler.
param(
    [string]$Database = "data/docs.db"
)

$ErrorActionPreference = "Stop"

Set-Location (Split-Path -Parent $PSScriptRoot)

$python = $env:FILE_SORTER_PYTHON
if ([string]::IsNullOrWhiteSpace($python)) {
    $command = Get-Command python -ErrorAction SilentlyContinue
    if (-not $command) {
        throw "Python was not found in PATH."
    }
    $python = $command.Source
}

& $python doc_manager\main.py --db $Database queue run --loop
