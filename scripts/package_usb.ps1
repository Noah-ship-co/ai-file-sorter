# Build a USB-ready package with project files, Ollama, selected models and optional embedded Python.
param(
    [string]$Output = "dist\ai-file-sorter-usb",
    [string]$OllamaSource = "D:\local_ai\ollama",
    [string]$PythonZip = "",
    [string]$PythonVersion = "3.11.9",
    [string]$DownloadCache = "dist\download-cache",
    [switch]$SkipPython,
    [switch]$SkipPip,
    [switch]$SkipModelPull
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Target = if ([System.IO.Path]::IsPathRooted($Output)) {
    $Output
} else {
    Join-Path $ProjectRoot $Output
}
$Models = @("qwen2.5:1.5b", "qwen2.5vl:3b")
$DownloadCachePath = if ([System.IO.Path]::IsPathRooted($DownloadCache)) {
    $DownloadCache
} else {
    Join-Path $ProjectRoot $DownloadCache
}

function Invoke-Step($Name, $ScriptBlock) {
    Write-Host ""
    Write-Host "== $Name =="
    & $ScriptBlock
}

function Convert-ModelToManifestPath($ModelsDir, $ModelName) {
    $parts = $ModelName.Split(":", 2)
    $name = $parts[0]
    $tag = if ($parts.Count -gt 1) { $parts[1] } else { "latest" }
    return Join-Path $ModelsDir "manifests\registry.ollama.ai\library\$name\$tag"
}

function Copy-OllamaBlob($ModelsDir, $TargetModelsDir, $Digest) {
    if ([string]::IsNullOrWhiteSpace($Digest) -or -not $Digest.StartsWith("sha256:")) {
        return
    }
    $fileName = $Digest.Replace(":", "-")
    $source = Join-Path $ModelsDir "blobs\$fileName"
    $target = Join-Path $TargetModelsDir "blobs\$fileName"
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Missing Ollama blob: $source"
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath $source -Destination $target -Force
}

function Ensure-OllamaModel($OllamaExe, $ModelsDir, $ModelName) {
    $manifest = Convert-ModelToManifestPath $ModelsDir $ModelName
    if (Test-Path -LiteralPath $manifest) {
        return
    }
    if ($SkipModelPull) {
        throw "Model manifest not found and SkipModelPull was set: $ModelName"
    }
    Write-Host "Pulling missing model: $ModelName"
    $env:OLLAMA_MODELS = $ModelsDir
    Ensure-OllamaService $OllamaExe
    $body = @{ name = $ModelName; stream = $false } | ConvertTo-Json
    Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/pull" -Method Post -Body $body -ContentType "application/json" -TimeoutSec 1800 | Out-Null
    if (-not (Test-Path -LiteralPath $manifest)) {
        throw "ollama pull finished but manifest was not found under $ModelsDir. Stop other Ollama services and retry."
    }
}

function Ensure-OllamaService($OllamaExe) {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 3 | Out-Null
        return
    } catch {
    }

    Start-Process `
        -FilePath $OllamaExe `
        -ArgumentList "serve" `
        -WorkingDirectory (Split-Path -Parent $OllamaExe) `
        -WindowStyle Hidden | Out-Null
    Start-Sleep -Seconds 3
    Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 10 | Out-Null
}

function Stop-TargetOllamaProcesses($Target) {
    $targetRoot = [System.IO.Path]::GetFullPath($Target).TrimEnd("\", "/")
    Get-CimInstance Win32_Process -Filter "Name = 'ollama.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
        $commandLine = $_.CommandLine
        $executablePath = $_.ExecutablePath
        if (($commandLine -and $commandLine.StartsWith($targetRoot, [System.StringComparison]::OrdinalIgnoreCase)) -or
            ($executablePath -and $executablePath.StartsWith($targetRoot, [System.StringComparison]::OrdinalIgnoreCase))) {
            Write-Host "Stopping target Ollama process: $($_.ProcessId)"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
}

function Copy-OllamaModel($ModelsDir, $TargetModelsDir, $ModelName) {
    $manifest = Convert-ModelToManifestPath $ModelsDir $ModelName
    if (-not (Test-Path -LiteralPath $manifest)) {
        throw "Model manifest not found: $manifest"
    }
    $modelsRoot = (Resolve-Path -LiteralPath $ModelsDir).Path.TrimEnd("\", "/")
    $manifestPath = (Resolve-Path -LiteralPath $manifest).Path
    $relativeManifest = $manifestPath.Substring($modelsRoot.Length).TrimStart("\", "/")
    $targetManifest = Join-Path $TargetModelsDir $relativeManifest
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $targetManifest) | Out-Null
    Copy-Item -LiteralPath $manifest -Destination $targetManifest -Force

    $json = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
    Copy-OllamaBlob $ModelsDir $TargetModelsDir $json.config.digest
    foreach ($layer in @($json.layers)) {
        Copy-OllamaBlob $ModelsDir $TargetModelsDir $layer.digest
    }
}

function Resolve-PythonZip($PythonZip, $PythonVersion, $DownloadCachePath) {
    if (-not [string]::IsNullOrWhiteSpace($PythonZip)) {
        if (-not (Test-Path -LiteralPath $PythonZip)) {
            throw "Python zip not found: $PythonZip"
        }
        return (Resolve-Path -LiteralPath $PythonZip).Path
    }

    New-Item -ItemType Directory -Force -Path $DownloadCachePath | Out-Null
    $fileName = "python-$PythonVersion-embed-amd64.zip"
    $cachedZip = Join-Path $DownloadCachePath $fileName
    if (Test-Path -LiteralPath $cachedZip) {
        Write-Host "Using cached embedded Python: $cachedZip"
        return $cachedZip
    }

    $url = "https://www.python.org/ftp/python/$PythonVersion/$fileName"
    Write-Host "Downloading embedded Python: $url"
    Invoke-WebRequest -Uri $url -OutFile $cachedZip -TimeoutSec 1800
    if (-not (Test-Path -LiteralPath $cachedZip)) {
        throw "Failed to download embedded Python: $url"
    }
    return $cachedZip
}

function Enable-EmbeddedPythonSite($PythonDir) {
    $pth = Get-ChildItem -LiteralPath $PythonDir -Filter "python*._pth" -File | Select-Object -First 1
    if (-not $pth) {
        return
    }
    $lines = Get-Content -LiteralPath $pth.FullName
    $updated = @()
    $hasSitePackages = $false
    $hasImportSite = $false
    foreach ($line in $lines) {
        if ($line.Trim() -eq "Lib\site-packages") {
            $hasSitePackages = $true
        }
        if ($line.Trim() -eq "import site") {
            $updated += "import site"
            $hasImportSite = $true
        } elseif ($line.Trim() -eq "#import site") {
            $updated += "import site"
            $hasImportSite = $true
        } else {
            $updated += $line
        }
    }
    if (-not $hasSitePackages) {
        $updated += "Lib\site-packages"
    }
    if (-not $hasImportSite) {
        $updated += "import site"
    }
    $updated | Set-Content -LiteralPath $pth.FullName -Encoding ASCII
}

Invoke-Step "Prepare target" {
    if (Test-Path -LiteralPath $Target) {
        Stop-TargetOllamaProcesses $Target
        Start-Sleep -Seconds 1
        try {
            Remove-Item -LiteralPath $Target -Recurse -Force
        } catch {
            $retryTarget = "$Target.delete-$(Get-Date -Format 'yyyyMMddHHmmss')"
            Write-Host "Could not remove existing target, moving it aside: $retryTarget"
            Move-Item -LiteralPath $Target -Destination $retryTarget -Force
        }
    }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    Write-Host "Target: $Target"
}

Invoke-Step "Copy project files" {
    foreach ($item in @("doc_manager", "scripts", "config", "deploy", "README.md", "requirements.txt", "environment.yml", "pytest.ini", "start_gui.bat")) {
        $source = Join-Path $ProjectRoot $item
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination $Target -Recurse -Force
        }
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $Target "data") | Out-Null
}

Invoke-Step "Copy Ollama runtime" {
    if (-not (Test-Path -LiteralPath $OllamaSource)) {
        throw "Ollama source not found: $OllamaSource"
    }
    $targetOllama = Join-Path $Target "ollama"
    New-Item -ItemType Directory -Force -Path $targetOllama | Out-Null
    foreach ($item in @("standalone", "app", "lib", "ollama.exe", "vc_redist.x64.exe")) {
        $source = Join-Path $OllamaSource $item
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination $targetOllama -Recurse -Force
        }
    }
}

Invoke-Step "Copy selected Ollama models" {
    $sourceModels = Join-Path $OllamaSource "models"
    $targetModels = Join-Path $Target "ollama\models"
    $ollamaExe = Join-Path $OllamaSource "standalone\ollama.exe"
    if (-not (Test-Path -LiteralPath $ollamaExe)) {
        $ollamaExe = Join-Path $OllamaSource "ollama.exe"
    }
    if (-not (Test-Path -LiteralPath $ollamaExe)) {
        throw "Ollama executable not found under: $OllamaSource"
    }
    foreach ($model in $Models) {
        Ensure-OllamaModel $ollamaExe $sourceModels $model
        Copy-OllamaModel $sourceModels $targetModels $model
        Write-Host "Copied model: $model"
    }
}

if (-not $SkipPython) {
    Invoke-Step "Install embedded Python" {
        $pythonDir = Join-Path $Target "python"
        New-Item -ItemType Directory -Force -Path $pythonDir | Out-Null
        $resolvedPythonZip = Resolve-PythonZip $PythonZip $PythonVersion $DownloadCachePath
        Expand-Archive -LiteralPath $resolvedPythonZip -DestinationPath $pythonDir -Force
        Enable-EmbeddedPythonSite $pythonDir
    }

    if (-not $SkipPip) {
        Invoke-Step "Install Python dependencies into USB package" {
            $pythonExe = Join-Path $Target "python\python.exe"
            $requirements = Join-Path $Target "requirements.txt"
            $getPip = Join-Path $DownloadCachePath "get-pip.py"
            if (-not (Test-Path -LiteralPath $getPip)) {
                Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip -TimeoutSec 1800
            }
            & $pythonExe $getPip
            if ($LASTEXITCODE -ne 0) { throw "get-pip.py failed" }
            & $pythonExe -m pip install --upgrade pip
            if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed" }
            & $pythonExe -m pip install --ignore-installed --no-deps setuptools
            if ($LASTEXITCODE -ne 0) { throw "setuptools repair failed" }
            & $pythonExe -m pip install -r $requirements
            if ($LASTEXITCODE -ne 0) { throw "dependency installation failed" }
        }

        Invoke-Step "Verify embedded Python dependencies" {
            $pythonExe = Join-Path $Target "python\python.exe"
            $verifyCode = @"
import importlib.util
import sys

required = {
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "pydantic": "pydantic",
    "openpyxl": "openpyxl",
    "docx": "python-docx",
    "fitz": "PyMuPDF",
    "PIL": "Pillow",
    "cv2": "opencv-python",
    "sentence_transformers": "sentence-transformers",
    "transformers": "transformers",
    "torch": "torch",
    "faiss": "faiss-cpu",
    "numpy": "numpy",
    "jieba": "jieba",
    "paddleocr": "paddleocr",
    "faster_whisper": "faster-whisper",
    "cryptography": "cryptography",
    "pytest": "pytest",
    "httpx": "httpx",
}
missing = [package for module, package in required.items() if importlib.util.find_spec(module) is None]
if missing:
    print("Missing packages in embedded Python: " + ", ".join(missing))
    sys.exit(1)
print("Embedded Python dependency check passed.")
"@
            & $pythonExe -c $verifyCode
            if ($LASTEXITCODE -ne 0) { throw "embedded Python dependency verification failed" }
        }
    } else {
        Write-Host "SkipPip was set. The USB package will include python.exe but not Python dependencies. Target machines without Python will not be able to run it directly."
    }
}

Invoke-Step "Write USB readme" {
    $readme = @(
        "# AI File Sorter USB Package",
        "",
        "1. Double-click start_gui.bat.",
        "2. Click Start Ollama if the model service is not running.",
        "3. Choose the folder to classify, output folder and classified folder.",
        "4. Use Build Index and Semantic Search after scanning files.",
        "",
        "Bundled models:",
        "- qwen2.5:1.5b",
        "- qwen2.5vl:3b",
        "",
        "The package uses local python\\python.exe when present, so the target Windows system does not need Python installed.",
        "This package was built with embedded Python and installed requirements unless -SkipPython or -SkipPip was explicitly used.",
        "Do not build the final no-Python package with -SkipPip, because that skips installing requirements.txt into embedded Python."
    )
    $readme | Set-Content -LiteralPath (Join-Path $Target "USB_README.md") -Encoding UTF8
}

Write-Host ""
Write-Host "USB package created: $Target"
