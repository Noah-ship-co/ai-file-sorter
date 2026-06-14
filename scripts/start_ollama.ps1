# This script starts local Ollama. In a USB package it uses the local ollama\models
# directory; during development it falls back to D:\local_ai\ollama.
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PortableBaseDir = Join-Path -Path $ProjectRoot -ChildPath "ollama"
$DevBaseDir = "D:\local_ai\ollama"

if (Test-Path -LiteralPath (Join-Path -Path $PortableBaseDir -ChildPath "standalone\ollama.exe")) {
    $BaseDir = $PortableBaseDir
} else {
    $BaseDir = $DevBaseDir
}

$OllamaExe = Join-Path -Path $BaseDir -ChildPath "standalone\ollama.exe"
if (-not (Test-Path -LiteralPath $OllamaExe)) {
    $OllamaExe = Join-Path -Path $BaseDir -ChildPath "ollama.exe"
}
$ModelsDir = Join-Path -Path $BaseDir -ChildPath "models"

if (-not (Test-Path -LiteralPath $OllamaExe)) {
    Write-Error "Ollama executable was not found: $OllamaExe"
    exit 1
}

New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
$env:OLLAMA_MODELS = $ModelsDir

if (Get-Process ollama -ErrorAction SilentlyContinue) {
    Write-Output "Ollama is already running. Models directory: $ModelsDir"
    exit 0
}

Start-Process -FilePath $OllamaExe -ArgumentList "serve" -WorkingDirectory (Split-Path -Path $OllamaExe) -WindowStyle Hidden
Start-Sleep -Seconds 3
Write-Output "Ollama started. Models directory: $ModelsDir"
