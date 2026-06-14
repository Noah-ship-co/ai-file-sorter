# Copy project files into a local dist directory for packaging.
param(
    [string]$Output = "dist\ai-file-sorter-local"
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$target = Join-Path $projectRoot $Output
New-Item -ItemType Directory -Force -Path $target | Out-Null

$items = @("doc_manager", "scripts", "config", "deploy", "README.md")
foreach ($item in $items) {
    $source = Join-Path $projectRoot $item
    if (Test-Path -LiteralPath $source) {
        Copy-Item -Path $source -Destination $target -Recurse -Force
    }
}

Get-ChildItem -Path $projectRoot -Filter "*.md" -File | Where-Object { $_.Name -ne "README.md" } | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination $target -Force
}

$readme = @(
    "# Local AI File Sorter Package",
    "",
    "1. Install Python dependencies.",
    "2. Start local Ollama.",
    "3. Run scripts\start_workbench.ps1 to open the workbench.",
    "4. Run scripts\start_watch.ps1 to watch folders."
)
$readme | Set-Content -Path (Join-Path $target "PACKAGED_README.md") -Encoding UTF8

Write-Host "Package created: $target"
