# Start the local web workbench.
param(
    [string]$HostName = "127.0.0.1",
    [int]$Port = 8765,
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

& $python doc_manager\main.py --db $Database serve --host $HostName --port $Port
