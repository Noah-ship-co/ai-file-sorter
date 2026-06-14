# Watch folders and send new files into the sorting flow.
param(
    [Parameter(Mandatory = $true)]
    [string[]]$Roots,
    [string]$Output = "classification_results",
    [string]$ClassifiedOutput = "classified_output",
    [string]$Action = "plan",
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

$argsList = @("doc_manager\main.py", "--db", $Database, "watch", "--output", $Output, "--classified-output", $ClassifiedOutput, "--action", $Action)
foreach ($root in $Roots) {
    $argsList += @("--root", $root)
}

& $python @argsList
