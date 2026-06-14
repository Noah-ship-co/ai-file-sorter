# Local installer/check script for the AI file sorter.
param(
    [switch]$CreateDesktopShortcut,
    [string]$WorkbenchPort = "8765",
    [switch]$SkipPip
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

function Test-CommandExists($Name) {
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Invoke-Step($Name, $ScriptBlock) {
    Write-Host ""
    Write-Host "== $Name =="
    & $ScriptBlock
}

Write-Host "== Local AI File Sorter setup check =="

$PythonExe = $env:FILE_SORTER_PYTHON
$PythonBaseArgs = @()
if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    if (Test-CommandExists python) {
        $PythonExe = "python"
    } elseif (Test-CommandExists py) {
        $PythonExe = "py"
        $PythonBaseArgs = @("-3")
    } else {
        Write-Error "Python was not found. Please install Python 3.11+ and add it to PATH."
        exit 1
    }
}

function Invoke-Python {
    & $PythonExe @PythonBaseArgs @args
}

function Format-PythonCommand {
    $parts = @($PythonExe) + $PythonBaseArgs
    return ($parts | ForEach-Object {
        if ($_ -match "\s") {
            return "`"$_`""
        }
        return $_
    }) -join " "
}

$PythonDisplay = Format-PythonCommand
Write-Host "Project root: $ProjectRoot"
Write-Host "Python command: $PythonDisplay"

if (-not $SkipPip) {
    Invoke-Step "Upgrade pip" {
        Invoke-Python -m pip install --upgrade pip
    }

    Invoke-Step "Install Python dependencies" {
        Invoke-Python -m pip install -r requirements.txt
    }
} else {
    Write-Host "SkipPip was set. Python dependency installation is skipped."
}

Invoke-Step "Initialize policy file" {
    if (-not (Test-Path -LiteralPath "config\policies.json")) {
        Invoke-Python doc_manager\main.py policy init
    } else {
        Write-Host "Policy file already exists."
    }
}

Invoke-Step "Check Ollama service" {
    $ollamaOk = $false
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5 | Out-Null
        $ollamaOk = $true
    } catch {
        Write-Warning "Ollama service is not reachable. You can click 'Start Ollama' in the GUI and retry."
    }

    if ($ollamaOk) {
        Write-Host "Ollama service is reachable. Checking model list..."
        $tags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags"
        $names = @($tags.models | ForEach-Object { $_.name })
        foreach ($model in @("qwen2.5:1.5b", "qwen2.5vl:3b")) {
            if ($names -notcontains $model) {
                Write-Warning "Missing model: $model. Run: ollama pull $model"
            } else {
                Write-Host "Model exists: $model"
            }
        }
    }
}

Invoke-Step "Check ffmpeg" {
    if (-not (Test-CommandExists ffmpeg)) {
        Write-Warning "ffmpeg was not found in PATH. Video keyframes and audio features need ffmpeg."
    } else {
        Write-Host "ffmpeg is available."
    }
}

Invoke-Step "Run project diagnostics" {
    Invoke-Python doc_manager\main.py doctor
}

if ($CreateDesktopShortcut) {
    Invoke-Step "Create desktop launcher" {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shortcut = Join-Path $desktop "start_ai_file_sorter.ps1"
        $launcher = @(
            "Set-Location `"$ProjectRoot`"",
            "$PythonDisplay doc_manager\main.py serve --host 127.0.0.1 --port $WorkbenchPort"
        )
        $launcher | Set-Content -Path $shortcut -Encoding UTF8
        Write-Host "Desktop launcher created: $shortcut"
    }
}

Write-Host ""
Write-Host "Setup check finished."
Write-Host "Start workbench: $PythonDisplay doc_manager\main.py serve --host 127.0.0.1 --port $WorkbenchPort"
