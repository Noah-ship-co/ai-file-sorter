# Register workbench and scheduler tasks at Windows logon.
param(
    [string]$TaskPrefix = "AIFileSorter",
    [string]$ProjectRoot = "",
    [string]$Database = "data/docs.db",
    [int]$WorkbenchPort = 8765
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $ProjectRoot = Split-Path -Parent $PSScriptRoot
}

function Resolve-Python {
    if (-not [string]::IsNullOrWhiteSpace($env:FILE_SORTER_PYTHON)) {
        return $env:FILE_SORTER_PYTHON
    }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }
    throw "Python was not found in PATH."
}

$python = Resolve-Python
$workbenchArgs = "doc_manager\main.py --db `"$Database`" serve --host 127.0.0.1 --port $WorkbenchPort"
$schedulerArgs = "doc_manager\main.py --db `"$Database`" queue run --loop"
$workbenchAction = New-ScheduledTaskAction -Execute $python -Argument $workbenchArgs -WorkingDirectory $ProjectRoot
$schedulerAction = New-ScheduledTaskAction -Execute $python -Argument $schedulerArgs -WorkingDirectory $ProjectRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn

Register-ScheduledTask -TaskName "$TaskPrefix-Workbench" -Action $workbenchAction -Trigger $trigger -Description "Start local AI file sorter workbench" -Force | Out-Null
Register-ScheduledTask -TaskName "$TaskPrefix-Scheduler" -Action $schedulerAction -Trigger $trigger -Description "Start local AI file sorter queue scheduler" -Force | Out-Null

Write-Host "Scheduled tasks installed: $TaskPrefix-Workbench, $TaskPrefix-Scheduler"
