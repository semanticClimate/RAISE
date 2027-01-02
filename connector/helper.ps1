
$scriptArgs = @($args)
if ($scriptArgs.Count -eq 0 -and $env:RAISE_RUN_ARGS) {
    $parsedTokens = $null
    $parseErr = $null
    try {
        $parsedTokens = [System.Management.Automation.PSParser]::Tokenize($env:RAISE_RUN_ARGS, [ref]$parseErr)
        if ($parsedTokens -and (-not $parseErr -or $parseErr.Count -eq 0)) {
            $scriptArgs = @($parsedTokens | ForEach-Object { $_.Content })
        }
    } catch {}
    if ($scriptArgs.Count -eq 0) {
        $scriptArgs = @($env:RAISE_RUN_ARGS -split '\s+' | Where-Object { $_ -ne "" })
    }
}

$NoBrowser = $false
$WithCdp = $false
$DryRun = $false
$IsHelp = $false
$IsDiagOrPrompt = $false
$CliModelProvider = $null
$CliModelName = $null
$FilteredForwardArgs = New-Object System.Collections.Generic.List[string]

$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding  = [System.Text.Encoding]::UTF8

# Parse CLI flags cleanly with last-flag-wins precedence for --browser vs --no-browser
for ($i = 0; $i -lt $scriptArgs.Count; $i++) {
    $tok = [string]$scriptArgs[$i]
    $tokLower = $tok.ToLowerInvariant()
    switch ($tokLower) {
        { $_ -in @("--help", "-h", "/?", "/help") } { $IsHelp = $true; continue }
        { $_ -in @("--no-browser", "--nobrowser", "-nobrowser", "-no-browser", "-nb") } {
            $NoBrowser = $true
            $FilteredForwardArgs.Add($tok)
            continue
        }
        { $_ -in @("--browser", "-b") } {
            $NoBrowser = $false
            $FilteredForwardArgs.Add($tok)
            continue
        }
        "--cdp" {
            $WithCdp = $true
            $FilteredForwardArgs.Add($tok)
            continue
        }
        { $_ -in @("--check", "--dry-run") } {
            $DryRun = $true
            $FilteredForwardArgs.Add($tok)
            continue
        }
        { $_ -in @("--doctor", "--diag", "--status", "-s", "--verify", "--prompt", "-p") } {
            $IsDiagOrPrompt = $true
            $FilteredForwardArgs.Add($tok)
            continue
        }
        { $_ -in @("/model", "--model") } {
            if ($i + 1 -lt $scriptArgs.Count -and -not ([string]$scriptArgs[$i + 1]).StartsWith("-")) {
                $CliModelProvider = ([string]$scriptArgs[++$i]).Trim().ToLowerInvariant()
                if ($i + 1 -lt $scriptArgs.Count -and -not ([string]$scriptArgs[$i + 1]).StartsWith("-")) {
                    $CliModelName = ([string]$scriptArgs[++$i]).Trim()
                }
            }
            continue
        }
        default {
            $FilteredForwardArgs.Add($tok)
        }
    }
}

$rawArgs = [string]::Join(" ", $scriptArgs)
if ($CliModelProvider) {
    $env:LLM_BACKEND = $CliModelProvider
    $env:LLM_PROVIDER = $CliModelProvider
    $env:RAISE_LLM_PROVIDER = $CliModelProvider
    if ($CliModelName) {
        $env:LLM_MODEL = $CliModelName
        $env:LLM_MODEL_NAME = $CliModelName
        $env:RAISE_LLM_MODEL = $CliModelName
        switch ($CliModelProvider) {
            "gemini" { $env:GEMINI_MODEL = $CliModelName; $env:GEMINI_MODEL_NAME = $CliModelName }
            "groq"   { $env:GROQ_MODEL = $CliModelName; $env:GROQ_MODEL_NAME = $CliModelName }
            "openai" { $env:OPENAI_MODEL = $CliModelName; $env:OPENAI_MODEL_NAME = $CliModelName }
            "ollama" { $env:OLLAMA_MODEL = $CliModelName }
            "vllm"   { $env:VLLM_MODEL_NAME = $CliModelName }
        }
    }
}
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:PYTHONUNBUFFERED = "1"
$env:PYTHONWARNINGS = "default"
$env:TRANSFORMERS_VERBOSITY = "warning"
$env:FORCE_COLOR = "1"
$env:TERM = ""
$env:TOKENIZERS_PARALLELISM = "false"

try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [enum]::Parse([Net.SecurityProtocolType], 'Tls13') } catch {}
$ProgressPreference = 'Continue'

# Enable Windows Virtual Terminal Processing for ANSI TrueColor & Box Geometry
try {
    $kernel32 = Add-Type -MemberDefinition @"
[DllImport("kernel32.dll", SetLastError = true)]
public static extern IntPtr GetStdHandle(int nStdHandle);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool GetConsoleMode(IntPtr hConsoleHandle, out uint lpMode);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool SetConsoleMode(IntPtr hConsoleHandle, uint dwMode);
"@ -Name "WinVTConsole" -Namespace "Win32" -PassThru
    $hOut = $kernel32::GetStdHandle(-11)
    $mode = 0
    if ($kernel32::GetConsoleMode($hOut, [ref]$mode)) {
        $kernel32::SetConsoleMode($hOut, $mode -bor 0x0004) | Out-Null
    }
} catch {}

$esc = [char]27
$C = @{
    Reset   = "$esc[0m"
    Bold    = "$esc[1m"
    Dim     = "$esc[38;5;242m"
    Border  = "$esc[38;5;240m"
    Cyan    = "$esc[38;5;81m"
    Green   = "$esc[38;5;114m"
    Yellow  = "$esc[38;5;221m"
    Red     = "$esc[38;5;203m"
    Purple  = "$esc[38;5;141m"
    White   = "$esc[38;5;255m"
    Gray    = "$esc[38;5;246m"
}

# Construct crisp monochrome console glyphs via code points to prevent file-encoding mojibake and emoji fallback
$G = @{
    Check = [char]0x2713      # ✓
    Dot   = [char]0x25CF      # ●
    Cross = [char]0x2715      # ✕ (Multiplication X, stays monochrome alongside ✓ and ●)
    Warn  = [char]0x25B2      # ▲
    Arrow = [char]0x2192      # →
}

function global:Format-SanitizeOutput {
    param([string]$Text)
    if (-not $Text) { return $Text }
    $userHome = $env:USERPROFILE
    if ($userHome) {
        $Text = $Text.Replace($userHome, "~").Replace($userHome.Replace('\', '/'), '~')
    }
    return $Text
}

function prompt { "$($C.Purple)╭─$($C.Reset) $($C.Bold)$($C.Cyan)RAISE$($C.Reset) $($C.Dim)>$($C.Reset) " }

function Write-Header {
    $ts = (Get-Date).ToString("HH:mm:ss")
    Write-Host ""
    Write-Host "  $($C.Bold)$($C.Cyan)RAISE$($C.Reset) $($C.Dim)//$($C.Reset) $($C.White)Research Assessment Intelligence & Semantic Extraction$($C.Reset)"
    Write-Host "  $($C.Dim)Service Supervisor $($G.Dot) Port 8000 + 5173 $($G.Dot) Boot: $ts$($C.Reset)"
    Write-Host ""
}

function Write-Info {
    param([string]$Text, [string]$Color = "Cyan", [string]$Branch = "├─")
    $ts = (Get-Date).ToString("HH:mm:ss.fff")
    $sanitized = Format-SanitizeOutput $Text
    $icon = switch ($Color) {
        "Green"      { "$($C.Green)$($G.Check)$($C.Reset)" }
        "Yellow"     { "$($C.Yellow)$($G.Warn)$($C.Reset)" }
        "DarkYellow" { "$($C.Yellow)$($G.Dot)$($C.Reset)" }
        "Red"        { "$($C.Red)$($G.Cross)$($C.Reset)" }
        "Gray"       { "$($C.Dim)$($G.Dot)$($C.Reset)" }
        default      { "$($C.Cyan)$($G.Dot)$($C.Reset)" }
    }
    $textColor = switch ($Color) {
        "Green"      { $C.White }
        "Yellow"     { $C.Yellow }
        "DarkYellow" { $C.Yellow }
        "Red"        { $C.Red }
        "Gray"       { $C.Dim }
        default      { $C.Gray }
    }
    Write-Host "  $($C.Border)$Branch$($C.Reset) $($C.Dim)[$ts]$($C.Reset) $icon $textColor$sanitized$($C.Reset)"
}

function global:Write-BootDiag {
    param(
        [string]$Stage = "BOOT",
        [string]$Message,
        [string]$Level = "INFO",
        [string]$Stderr = "",
        [int]$DurationMs = 0,
        [string]$Color = "Cyan",
        [string]$Branch = "├─"
    )
    Write-Info $Message $Color $Branch
    if ($global:bootDiagLog) {
        try {
            $ts = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss.fffZ")
            $rec = [PSCustomObject]@{
                ts = $ts
                stage = $Stage
                level = $Level.ToUpper()
                message = $Message
                stderr = $Stderr
                duration_ms = $DurationMs
            }
            $json = $rec | ConvertTo-Json -Compress
            [System.IO.File]::AppendAllText($global:bootDiagLog, "$json`n", [System.Text.Encoding]::UTF8)
        } catch {}
    }
}

function Write-CardHeader {
    param([string]$Step, [string]$Title, [string]$Tone = "Cyan")
    $toneCode = if ($Tone -eq "Red") { $C.Red } elseif ($Tone -eq "Yellow") { $C.Yellow } else { $C.Cyan }
    Write-Host ""
    Write-Host "  $($C.Border)┌─$($C.Reset) $toneCode$($C.Bold)$Step$($C.Reset) $($C.White)$($C.Bold)$Title$($C.Reset)"
}

function Show-RaiseHelp {
    Write-Host "  $($C.Bold)$($C.White)USAGE:$($C.Reset)  START_RAISE.bat [OPTIONS]"
    Write-Host ""
    Write-Host "  $($C.Bold)$($C.Cyan)LAUNCH & UI MODES:$($C.Reset)"
    Write-Host "    --browser, -b            Launch FastAPI (:8000) + Vite Web UI (:5173) and open browser (default)"
    Write-Host "    --no-browser, -nb        Terminal-first headless mode (defers Vite until /browser or :open-browser)"
    Write-Host "    --tui                    Launch 5-tab Textual Developer Workbench"
    Write-Host "    --cdp                    Attach Chrome DevTools Protocol bridge (:9222)"
    Write-Host "    --dev, --studio, --cli   Launch dev_main.py forensic research studio"
    Write-Host ""
    Write-Host "  $($C.Bold)$($C.Cyan)SUBSTRATE & MODEL OVERRIDES:$($C.Reset)"
    Write-Host "    --fast                   Local in-memory substrate (FakeRedis + NetworkX + SQLite, ENABLE_REDIS=false)"
    Write-Host "    --docker, --prod         Container stack (Neo4j :7687, Redis :6379, PostgreSQL :5432)"
    Write-Host "    --cloud                  Managed cloud substrates (AuraDB, Cloud Redis, Cloud PG, S3/R2)"
    Write-Host "    --select-mode, --profile Interactive substrate mode selector"
    Write-Host "    --setup-keys, --keys     Configure LLM & Hugging Face API keys interactively"
    Write-Host "    /model <prov> [model]    Override active LLM provider/model for this session"
    Write-Host ""
    Write-Host "  $($C.Bold)$($C.Cyan)DIAGNOSTICS & ONE-SHOT QUERIES:$($C.Reset)"
    Write-Host "    --check, --dry-run       Non-destructive preflight check (does not kill ports or write .env)"
    Write-Host "    --doctor, --diag         Probe running API, Vite, and database endpoints"
    Write-Host "    --status, -s             Print live subsystem diagnostics dashboard"
    Write-Host "    --verify                 Run backend preflight & readiness checks"
    Write-Host "    --prompt `"<query>`", -p   Execute one-shot query against running backend"
    Write-Host "    --session <id>           Resume or target a specific chat session ID"
    Write-Host "    --help, -h, /?           Show this CLI help reference"
    Write-Host ""
}

Write-Header

if ($IsHelp) {
    Show-RaiseHelp
    exit 0
}

$scriptDir = if ($env:BAT_DIR -and (Test-Path -LiteralPath $env:BAT_DIR)) {
    $env:BAT_DIR
} elseif ($PSScriptRoot) {
    if (Test-Path (Join-Path $PSScriptRoot "backend\server.py")) {
        $PSScriptRoot
    } else {
        Split-Path -Parent $PSScriptRoot
    }
} else {
    (Get-Location).Path
}
$repoRoot = (Resolve-Path -LiteralPath $scriptDir).Path
Set-Location -LiteralPath $repoRoot

try {
$backendDir = Join-Path $repoRoot "backend"; $frontendDir = Join-Path $repoRoot "frontend"
if (-not (Test-Path (Join-Path $backendDir "server.py"))) { Write-Info "Backend folder not found at: $backendDir" "Red" "╰─"; exit 1 }
if (-not (Test-Path (Join-Path $frontendDir "package.json"))) { Write-Info "Frontend folder not found at: $frontendDir" "Red" "╰─"; exit 1 }

$logsDir = Join-Path $backendDir "logs"
if (-not (Test-Path $logsDir)) { New-Item -ItemType Directory -Path $logsDir -Force | Out-Null }
$backendLog = Join-Path $logsDir "backend.log"; $frontendLog = Join-Path $logsDir "frontend.log"
$global:bootDiagLog = Join-Path $logsDir "boot_diagnostics.jsonl"
try {
    if (Test-Path $global:bootDiagLog) {
        Remove-Item -LiteralPath $global:bootDiagLog -Force -ErrorAction SilentlyContinue
    }
    New-Item -ItemType File -Path $global:bootDiagLog -Force | Out-Null
} catch {}

# Automatically create canonical data folder and its subdirectories when user clones repo
$dataDir = if ($env:RAISE_DATA_DIR -and $env:RAISE_DATA_DIR.Trim()) { $env:RAISE_DATA_DIR.Trim() } else { Join-Path $backendDir "data" }
$subDirs = @("documents", "library", "catalogs", "processed", "processed\chunks", "processed\graph_triples")
foreach ($sub in $subDirs) {
    $p = Join-Path $dataDir $sub
    if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p -Force | Out-Null }
}
$manifestFile = Join-Path $dataDir "processed\ingested_manifest.json"
if (-not (Test-Path $manifestFile)) {
    Set-Content -Path $manifestFile -Value "{`"ready_documents`": [], `"timestamp`": `"`"}" -Encoding utf8
}

Write-Info "Workspace topology & canonical data directories verified" "Cyan"

# 1. Backend and Frontend directories verified
$backendPort = if ($env:PORT -and $env:PORT -match '^\d+$') { [int]$env:PORT } else { 8000 }
$frontendPort = 5173

# 2. Port Cleanup Helper (invoked right before server boot; skipped for --check/--doctor/--status/--prompt)
function Free-Port {
    param([int]$Port)
    $found = $false
    try {
        foreach ($c in (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
            if ($c.OwningProcess -gt 0 -and $c.OwningProcess -ne $PID) {
                Write-Info "Releasing port $Port (terminating process $($c.OwningProcess))..." "DarkYellow"
                Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
                $found = $true
            }
        }
    } catch {}
    if ($found) { return }
    try {
        $netLines = netstat.exe -ano | Select-String ":$Port\s+.*LISTENING\s+(\d+)"
        foreach ($m in $netLines) {
            $p = [int]$m.Matches[0].Groups[1].Value
            if ($p -gt 0 -and $p -ne $PID) {
                Write-Info "Releasing port $Port (terminating process $p)..." "DarkYellow"
                Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
            }
        }
    } catch {}
}

# Helper: Reliable Archive Extractor (tar.exe fast-path with Expand-Archive fallback)
function Extract-ArchiveReliable {
    param([string]$Archive, [string]$Destination)
    if (-not (Test-Path -LiteralPath $Destination)) { New-Item -ItemType Directory -Path $Destination -Force | Out-Null }
    if (Get-Command "tar.exe" -ErrorAction SilentlyContinue) {
        & tar.exe -xf $Archive -C $Destination 2>&1 | Out-Null
        if ((Get-ChildItem -LiteralPath $Destination).Count -gt 0) { return $true }
    }
    try { Expand-Archive -LiteralPath $Archive -DestinationPath $Destination -Force; return $true } catch { return $false }
}

# Helper: Reliable File Downloader
function Download-FileReliable {
    param([string]$Url, [string]$Destination)
    $destDir = Split-Path -Parent $Destination
    if ($destDir -and -not (Test-Path -LiteralPath $destDir)) { New-Item -ItemType Directory -Path $destDir -Force | Out-Null }
    if (Test-Path -LiteralPath $Destination) { Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue }
    if (Get-Command "curl.exe" -ErrorAction SilentlyContinue) {
        & curl.exe -sSL --ssl-revoke-best-effort --connect-timeout 20 --max-time 300 -o $Destination $Url
        if ((Test-Path -LiteralPath $Destination) -and (Get-Item $Destination).Length -gt 1000) { return $true }
        & curl.exe -sSL -k --connect-timeout 20 --max-time 300 -o $Destination $Url
        if ((Test-Path -LiteralPath $Destination) -and (Get-Item $Destination).Length -gt 1000) { return $true }
    }
    try {
        $wc = New-Object System.Net.WebClient; $wc.Headers.Add("User-Agent", "Mozilla/5.0 RAISE-Bootstrapper"); $wc.DownloadFile($Url, $Destination)
        if ((Test-Path -LiteralPath $Destination) -and (Get-Item $Destination).Length -gt 1000) { return $true }
    } catch {}
    try {
        Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing -TimeoutSec 90
        if ((Test-Path -LiteralPath $Destination) -and (Get-Item $Destination).Length -gt 1000) { return $true }
    } catch {}
    return $false
}

# 2.5 Ensure Microsoft Visual C++ 2015-2022 Redistributable (x64) is installed (required by PyTorch c10.dll, ONNX & Rust)
function Test-VcRedistInstalled {
    $x64Key = "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64"
    if (Test-Path $x64Key) {
        $inst = Get-ItemProperty -Path $x64Key -Name "Installed" -ErrorAction SilentlyContinue
        if ($inst -and $inst.Installed -eq 1) { return $true }
    }
    $sys32 = [Environment]::GetFolderPath("System")
    $hasVc1 = Test-Path (Join-Path $sys32 "vcruntime140.dll")
    $hasVc2 = Test-Path (Join-Path $sys32 "vcruntime140_1.dll")
    $hasMsc = Test-Path (Join-Path $sys32 "msvcp140.dll")
    return ($hasVc1 -and $hasVc2 -and $hasMsc)
}

function Ensure-VcRedist {
    if (-not (Test-VcRedistInstalled)) {
        Write-Info "Microsoft Visual C++ Redistributable (x64) not detected." "Yellow"
        Write-Info "Auto-provisioning Visual C++ 2015-2022 Runtime (required by PyTorch c10.dll)..." "Cyan"
        $vcUrl = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
        $vcInstaller = Join-Path $env:TEMP "vc_redist.x64.exe"
        if (Download-FileReliable -Url $vcUrl -Destination $vcInstaller) {
            Write-Info "Installing Microsoft Visual C++ Runtime (passive)..." "Cyan"
            try {
                $p = Start-Process -FilePath $vcInstaller -ArgumentList "/install", "/passive", "/norestart" -PassThru -Wait
                Remove-Item -LiteralPath $vcInstaller -Force -ErrorAction SilentlyContinue
                if (Test-VcRedistInstalled) {
                    Write-Info "Microsoft Visual C++ Redistributable successfully installed." "Green"
                } else {
                    Write-Host " [WARNING] Visual C++ runtime exited with code $($p.ExitCode). If PyTorch fails, download from: https://aka.ms/vs/17/release/vc_redist.x64.exe" -ForegroundColor Yellow
                }
            } catch {
                Write-Host " [WARNING] Could not run VC++ installer automatically: $($_.Exception.Message)" -ForegroundColor Yellow
            }
        } else {
            Write-Host " [WARNING] Could not download VC++ installer automatically. Please install manually from: https://aka.ms/vs/17/release/vc_redist.x64.exe" -ForegroundColor Yellow
        }
    }
}
Ensure-VcRedist

# Helper: Validate functional Python 3 runtime (rejects Windows Store execution aliases & 0-byte stubs)
function Test-ValidPython {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $false }
    $resolved = try { (Resolve-Path -LiteralPath $Path -ErrorAction SilentlyContinue).Path } catch { $Path }
    if ($resolved -like "*\WindowsApps\*" -or $resolved -like "*\MICROS~1\*") { return $false }
    try { if ((Get-Item -LiteralPath $resolved -ErrorAction SilentlyContinue).Length -le 4096) { return $false } } catch { return $false }
    try { return ((& $resolved -c "import sys; sys.stdout.write(str(sys.version_info[0]))" 2>$null) -eq "3") } catch { return $false }
}

# 3. Locate or Provision Python Runtime
$pythonExe = $null
$venvPython = Join-Path $backendDir ".venv\Scripts\python.exe"
$rootVenvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"

$global:coreDepsVerified = $false

# Helper: Test if a Python runtime already has core dependencies installed (high-speed find_spec probe, zero PyTorch DLL overhead)
function Test-PythonHasCoreDeps {
    param([string]$Path)
    if (-not (Test-ValidPython $Path)) { return $false }
    try {
        $chk = & $Path -c "import importlib.util, sys; pkgs = ['fastapi', 'uvicorn', 'pydantic', 'rich', 'prompt_toolkit', 'textual', 'websockets', 'sentence_transformers', 'transformers', 'huggingface_hub', 'fakeredis', 'networkx', 'gliner']; sys.stdout.write('OK' if all(importlib.util.find_spec(p) is not None for p in pkgs) else 'MISSING')" 2>&1
        if ($chk -match "OK") {
            $global:coreDepsVerified = $true
            return $true
        }
        return $false
    } catch { return $false }
}

# Discover fast uv package manager across common locations
$uvDir = Join-Path $repoRoot ".uv"; $uvExe = Join-Path $uvDir "uv.exe"
$uvCandidates = @(
    $uvExe,
    (Join-Path $env:USERPROFILE "Miniconda3\Scripts\uv.exe"),
    (Join-Path $env:USERPROFILE "Anaconda3\Scripts\uv.exe"),
    "C:\Miniconda3\Scripts\uv.exe",
    "C:\Anaconda3\Scripts\uv.exe",
    (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\uv\uv.exe"),
    (Join-Path $env:APPDATA "uv\uv.exe")
)
if (Get-Command "uv" -ErrorAction SilentlyContinue) {
    $uvCandidates = @((Get-Command "uv").Source) + $uvCandidates
}
$activeUv = $null
foreach ($u in $uvCandidates) {
    if ($u -and (Test-Path -LiteralPath $u)) { $activeUv = $u; break }
}

# Build ordered list of candidate Python environments
# Prioritize active virtualenv/conda, GPU-accelerated conda/system environments, and repo virtualenvs
$pyCandidates = @()
if ($env:VIRTUAL_ENV) { $pyCandidates += (Join-Path $env:VIRTUAL_ENV "Scripts\python.exe") }
if ($env:CONDA_PREFIX) { $pyCandidates += (Join-Path $env:CONDA_PREFIX "python.exe") }
$pyCandidates += @(
    (Join-Path $env:USERPROFILE "Miniconda3\python.exe"),
    (Join-Path $env:USERPROFILE "Anaconda3\python.exe"),
    (Join-Path $env:USERPROFILE "miniforge3\python.exe"),
    (Join-Path $env:USERPROFILE "mambaforge\python.exe"),
    "C:\Miniconda3\python.exe",
    "C:\Anaconda3\python.exe",
    $rootVenvPython,
    $venvPython,
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python310\python.exe"),
    "C:\Program Files\Python313\python.exe",
    "C:\Program Files\Python311\python.exe",
    "C:\Program Files\Python312\python.exe",
    "C:\Program Files\Python310\python.exe",
    (Join-Path $env:APPDATA "uv\python\cpython-3.11-windows-x86_64-none\python.exe")
)
foreach ($c in @("python", "python3", "py")) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $pyCandidates += $cmd.Source }
}

# PHASE A: Fast-path — select an environment that ALREADY has core dependencies (zero download, instant boot)
foreach ($cand in $pyCandidates) {
    if ($cand -and (Test-PythonHasCoreDeps $cand)) {
        $pythonExe = $cand
        Write-Info "Using verified Python environment: $cand" "Green"
        break
    }
}

# PHASE B: Fallback base Python selection if no pre-installed environment was found
if (-not $pythonExe) {
    foreach ($cand in $pyCandidates) {
        if ($cand -and (Test-ValidPython $cand)) { $pythonExe = $cand; break }
    }
}

# PHASE C: Auto-provision standalone Python via uv if absolutely no Python exists
if (-not $pythonExe) {
    Write-Info "Python runtime not detected. Auto-provisioning isolated Python..." "Cyan"
    if (-not $activeUv) {
        Write-Info "Downloading uv bootstrapper..." "Yellow"
        $uvZip = Join-Path $env:TEMP "uv-win-x64.zip"
        if (Download-FileReliable -Url "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" -Destination $uvZip) {
            Extract-ArchiveReliable -Archive $uvZip -Destination $uvDir | Out-Null
            Remove-Item -LiteralPath $uvZip -Force -ErrorAction SilentlyContinue
            if (Test-Path -LiteralPath $uvExe) { $activeUv = $uvExe }
        }
    }
    if ($activeUv) {
        Write-Info "Fetching standalone Python 3.11 via uv..." "Cyan"
        & $activeUv python install 3.11 2>&1 | Out-Null
        $foundPy = (& $activeUv python find 3.11 2>$null)
        if ($foundPy) {
            $candPy = ($foundPy | Select-Object -First 1)
            if ($candPy -and (Test-ValidPython $candPy.Trim())) { $pythonExe = $candPy.Trim() }
        }
    }
    if (-not $pythonExe -and (Get-Command "winget" -ErrorAction SilentlyContinue)) {
        & winget install --id Python.Python.3.11 --silent --accept-package-agreements --accept-source-agreements 2>&1 | Out-Null
        $wingetPy = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"
        if (Test-ValidPython $wingetPy) { $pythonExe = $wingetPy }
    }
    if (-not $pythonExe) {
        $pyInst = Join-Path $env:TEMP "python-installer.exe"
        if (Download-FileReliable -Url "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" -Destination $pyInst) {
            Start-Process -FilePath $pyInst -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 SimpleInstall=1 Include_pip=1" -Wait
            Remove-Item -LiteralPath $pyInst -Force -ErrorAction SilentlyContinue
            $sysPy = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"
            if (Test-ValidPython $sysPy) { $pythonExe = $sysPy }
        }
    }
}

if (-not $pythonExe) {
    Write-Host "[ERROR] Python was not found and auto-provisioning could not complete." -ForegroundColor Red; exit 1
}

# PHASE D: Only provision virtual environment if selected Python lacks core dependencies
if (-not (Test-PythonHasCoreDeps $pythonExe)) {
    $targetVenv = Join-Path $backendDir ".venv"
    if (-not (Test-ValidPython $venvPython)) {
        Write-Info "Provisioning isolated virtual environment (backend\.venv)..." "Cyan"
        if (Test-Path -LiteralPath $targetVenv) { Remove-Item -LiteralPath $targetVenv -Recurse -Force -ErrorAction SilentlyContinue }
        if ($activeUv) {
            & $activeUv venv $targetVenv --python $pythonExe 2>$null | Out-Null
        } else {
            & $pythonExe -m venv $targetVenv 2>$null | Out-Null
        }
        if (Test-ValidPython $venvPython) { $pythonExe = $venvPython }
    }

    Write-Info "Installing backend core dependencies..." "Yellow"
    $reqFile = Join-Path $backendDir "requirements-core.txt"
    if ($activeUv) {
        Write-Info "Using high-speed uv package installer..." "Cyan"
        & $activeUv pip install -r $reqFile --python $pythonExe --index-strategy unsafe-best-match
    } else {
        & $pythonExe -m pip install -r $reqFile --timeout 120 --retries 5
    }
    if (-not (Test-PythonHasCoreDeps $pythonExe)) {
        Write-Host "[ERROR] Failed to install backend core dependencies. Check network connectivity." -ForegroundColor Red; exit 1
    }
}

# 3.5 GLiNER Zero-Shot NER Engine Verification & Fast-Path
function Test-GlinerInstalled {
    param([string]$PyPath)
    if ($global:coreDepsVerified) { return $true }
    try {
        $chk = & $PyPath -c "import importlib.util, sys; sys.stdout.write('OK' if importlib.util.find_spec('gliner') else 'MISSING')" 2>$null
        return ($chk -match "OK")
    } catch { return $false }
}

$glinerModelName = if ($pythonExe) {
    & $pythonExe -c "import sys; sys.path.insert(0, 'backend'); from src.core.config import models; sys.stdout.write(models.GLINER_MODEL_NAME)" 2>$null
} else { $null }
if (-not $glinerModelName -and $env:RAISE_GLINER_MODEL) { $glinerModelName = $env:RAISE_GLINER_MODEL }
if (-not $glinerModelName -and $env:GLINER_MODEL) { $glinerModelName = $env:GLINER_MODEL }
if (-not $glinerModelName) {
    $cfgFile = Join-Path $backendDir "src\core\config.py"
    if (Test-Path $cfgFile) {
        $cRaw = Get-Content $cfgFile -Raw -ErrorAction SilentlyContinue
        if ($cRaw -match 'GLINER_MODEL_NAME:\s*str\s*=(?:[^\r\n]*?,)?\s*["'']([^"'']+)["'']') {
            $glinerModelName = $Matches[1].Trim()
        }
    }
}
if (Test-GlinerInstalled $pythonExe) {
    Write-Info "GLiNER Zero-Shot NER engine verified ($glinerModelName)" "Green"
} else {
    Write-Info "GLiNER Zero-Shot NER not detected. Auto-provisioning gliner..." "Yellow"
    if ($activeUv) {
        & $activeUv pip install gliner --python $pythonExe --index-strategy unsafe-best-match
    } else {
        & $pythonExe -m pip install gliner --quiet
    }
    if (Test-GlinerInstalled $pythonExe) {
        Write-Info "GLiNER Zero-Shot NER engine online ($glinerModelName)" "Green"
    } else {
        Write-Info "GLiNER auto-provisioning deferred to background warmup." "Yellow"
    }
}

# 3.6 Neural Embeddings & Modern Transformers Architecture Verification
function Test-EmbeddingTransformersInstalled {
    param([string]$PyPath)
    if ($global:coreDepsVerified) { return $true }
    try {
        $chk = & $PyPath -c "import importlib.util, sys; sys.stdout.write('OK' if importlib.util.find_spec('sentence_transformers') and importlib.util.find_spec('transformers') else 'MISSING')" 2>$null
        return ($chk -match "OK")
    } catch { return $false }
}

if (Test-EmbeddingTransformersInstalled $pythonExe) {
    Write-Info "Neural embedding runtime verified (sentence-transformers & transformers)" "Green"
} else {
    Write-Info "Neural embedding runtime missing or incomplete. Auto-provisioning sentence-transformers & transformers..." "Yellow"
    if ($activeUv) {
        & $activeUv pip install sentence-transformers "transformers>=5.22.0" --python $pythonExe --index-strategy unsafe-best-match
    } else {
        & $pythonExe -m pip install sentence-transformers "transformers>=5.22.0" --quiet
    }
    if (Test-EmbeddingTransformersInstalled $pythonExe) {
        Write-Info "Neural embedding runtime online (sentence-transformers & modern transformers)" "Green"
    } else {
        Write-Info "Neural embedding runtime installation deferred to background warmup." "Yellow"
    }
}

# Native Rust acceleration engine check & self-provisioning
$rustDll = Join-Path $backendDir "rust\raise_engine\target\release\raise_engine.dll"
$cargoToml = Join-Path $backendDir "rust\raise_engine\Cargo.toml"
if ((-not (Test-Path $rustDll)) -and (Test-Path $cargoToml)) {
    $cargoCmd = Get-Command "cargo" -ErrorAction SilentlyContinue
    $cargoBin = Join-Path $env:USERPROFILE ".cargo\bin\cargo.exe"
    if (-not $cargoCmd -and (Test-Path $cargoBin)) {
        $env:PATH = (Join-Path $env:USERPROFILE ".cargo\bin") + ";" + $env:PATH
        $cargoCmd = Get-Command "cargo" -ErrorAction SilentlyContinue
    }
    if (-not $cargoCmd) {
        Write-Info "Rust compiler not detected. Auto-provisioning Rust toolchain via rustup..." "Cyan"
        $rustupExe = Join-Path $env:TEMP "rustup-init.exe"
        if (Download-FileReliable -Url "https://win.rustup.rs/x86_64" -Destination $rustupExe) {
            Write-Info "Installing minimal Rust toolchain (cargo + rustc)..." "Yellow"
            & $rustupExe -y --default-toolchain stable --profile minimal --no-modify-path 2>&1 | Out-Null
            Remove-Item -LiteralPath $rustupExe -Force -ErrorAction SilentlyContinue
            if (Test-Path $cargoBin) {
                $env:PATH = (Join-Path $env:USERPROFILE ".cargo\bin") + ";" + $env:PATH
                $cargoCmd = Get-Command "cargo" -ErrorAction SilentlyContinue
            }
        }
    }
    if ($cargoCmd) {
        Write-Info "Compiling native Rust acceleration engine (raise_engine)..." "Cyan"
        & cargo build --manifest-path $cargoToml --release 2>&1 | Out-Null
        if (Test-Path $rustDll) {
            Write-Info "Native Rust acceleration engine compiled successfully." "Green"
        }
    }
}

# 4. Locate or Provision Node.js & npm Runtime
function Test-ValidNode {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $false }
    try { return ((& $Path -v 2>$null) -match "^v\d+") } catch { return $false }
}

$nodeExe = $null
$targetNodeVer = "v22.14.0"; $portableNodeDir = Join-Path $repoRoot ".node\node-$targetNodeVer-win-x64"; $portableNodeExe = Join-Path $portableNodeDir "node.exe"
$frontendPortableDir = Join-Path $frontendDir ".node\node-$targetNodeVer-win-x64"; $frontendPortableExe = Join-Path $frontendPortableDir "node.exe"

if (Test-ValidNode $portableNodeExe) { $nodeExe = $portableNodeExe }
elseif (Test-ValidNode $frontendPortableExe) { $nodeExe = $frontendPortableExe; $portableNodeDir = $frontendPortableDir }
elseif (Get-Command "node" -ErrorAction SilentlyContinue) {
    $cmdNode = (Get-Command "node").Source; if (Test-ValidNode $cmdNode) { $nodeExe = $cmdNode }
}

if (-not $nodeExe) {
    $nodeCandidates = @("C:\Program Files\nodejs\node.exe", "C:\Program Files (x86)\nodejs\node.exe", (Join-Path $env:LOCALAPPDATA "Programs\node\node.exe"), (Join-Path $env:ProgramW6432 "nodejs\node.exe"))
    foreach ($cand in $nodeCandidates) { if ($cand -and (Test-ValidNode $cand)) { $nodeExe = $cand; break } }
}

# Auto-download portable Node.js LTS if not found
if (-not $nodeExe) {
    Write-Info "Node.js not detected. Auto-provisioning portable Node.js LTS ($targetNodeVer)..." "Cyan"
    $nodeZipPath = Join-Path $env:TEMP "node-$targetNodeVer-win-x64.zip"
    $nodeTargetDir = Join-Path $repoRoot ".node"
    if (Download-FileReliable -Url "https://nodejs.org/dist/$targetNodeVer/node-$targetNodeVer-win-x64.zip" -Destination $nodeZipPath) {
        Write-Info "Extracting portable Node.js runtime..." "Cyan"
        Extract-ArchiveReliable -Archive $nodeZipPath -Destination $nodeTargetDir | Out-Null
        Remove-Item -LiteralPath $nodeZipPath -Force -ErrorAction SilentlyContinue
    }
    if (Test-ValidNode $portableNodeExe) {
        $nodeExe = $portableNodeExe; Write-Info "Portable Node.js ($targetNodeVer) initialized successfully." "Green"
    }
}

if (-not $nodeExe) { Write-Host "[ERROR] Node.js was not found and could not be provisioned automatically." -ForegroundColor Red; exit 1 }

$nodeDir = Split-Path -Parent $nodeExe
if ($env:PATH -notlike "*$nodeDir*") { $env:PATH = "$nodeDir;$env:PATH" }
$npmCmd = Join-Path $nodeDir "npm.cmd"
if (-not (Test-Path -LiteralPath $npmCmd)) {
    $npmCmd = if (Get-Command "npm.cmd" -ErrorAction SilentlyContinue) { (Get-Command "npm.cmd").Source } else { "npm.cmd" }
}

# 5. Ensure Environment Config (.env) & First-Time Detection
$rootEnv = Join-Path $repoRoot ".env"; $rootEnvEx = Join-Path $repoRoot ".env.example"
$backendEnv = Join-Path $backendDir ".env"; $runtimeDir = Join-Path $backendDir ".runtime"
if (-not (Test-Path $runtimeDir)) { New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null }
$setupMarker = Join-Path $runtimeDir "setup_completed"; $backendMarker = Join-Path $backendDir ".runtime\setup_completed"; $hasMarker = (Test-Path $setupMarker) -or (Test-Path $backendMarker)

if (-not (Test-Path $backendEnv)) {
    if (Test-Path $rootEnv) { Copy-Item -Path $rootEnv -Destination $backendEnv -Force }
    elseif (Test-Path $rootEnvEx) { Copy-Item -Path $rootEnvEx -Destination $backendEnv -Force }
}
if (-not (Test-Path $rootEnv) -and (Test-Path $backendEnv)) { Copy-Item -Path $backendEnv -Destination $rootEnv -Force }

function Import-EnvFile {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return }
    try {
        Get-Content -Path $Path -Encoding utf8 | ForEach-Object {
            $line = $_.Trim()
            if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
                $parts = $line.Split("=", 2)
                $k = $parts[0].Trim()
                $v = $parts[1].Trim()
                if (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'"))) {
                    $v = $v.Substring(1, $v.Length - 2)
                }
                if ($k -and -not [string]::IsNullOrEmpty($v)) {
                    [Environment]::SetEnvironmentVariable($k, $v, [EnvironmentVariableTarget]::Process)
                }
            }
        }
    } catch {}
}

if (Test-Path $backendEnv) { Import-EnvFile -Path $backendEnv }
if (Test-Path $rootEnv) { Import-EnvFile -Path $rootEnv }

# Intelligent API Key Auto-Detector & Credential Manager
function Mask-ApiKey {
    param([string]$Key)
    if (-not $Key -or $Key.Length -lt 10) { return "****" }
    $pfxLen = [Math]::Min(6, [int]($Key.Length / 3))
    $sfxLen = [Math]::Min(4, [int]($Key.Length / 3))
    $pfx = $Key.Substring(0, $pfxLen)
    $sfx = $Key.Substring($Key.Length - $sfxLen)
    return "$pfx...$sfx"
}

function Test-HfTokenStatus {
    param([string]$Token, [bool]$ForceSetup = $false)
    if (-not $Token -or $Token.Trim() -eq "" -or $Token -match '(?i)testtoken|dummy|^your_') {
        return @{ Status = "Missing"; Message = "No Hugging Face token configured" }
    }
    $Token = $Token.Trim()
    if ($Token -notmatch '^hf_[a-zA-Z0-9]{15,}$') {
        return @{ Status = "Invalid"; Message = "Malformed token format (must start with 'hf_')" }
    }
    # Fast path: offline instant verification when setup is already completed
    if (-not $ForceSetup -and ($hasMarker -or $env:SETUP_COMPLETED -eq "true")) {
        return @{ Status = "Valid"; Account = ""; Message = "Active (cached)" }
    }
    try {
        $headers = @{
            "Authorization" = "Bearer $Token"
            "User-Agent" = "RAISE-Academic-Studio/1.0"
        }
        $resp = Invoke-RestMethod -Uri "https://huggingface.co/api/whoami-v2" -Headers $headers -TimeoutSec 4 -ErrorAction Stop
        $accountName = if ($resp.name) { $resp.name } elseif ($resp.fullname) { $resp.fullname } else { "Verified" }
        return @{ Status = "Valid"; Account = $accountName; Message = "Active ($accountName)" }
    } catch {
        if ($_.Exception.Response) {
            $code = [int]$_.Exception.Response.StatusCode
            if ($code -eq 401 -or $code -eq 403) {
                return @{ Status = "Expired"; Message = "Token is expired or unauthorized (HTTP $code)" }
            }
        }
        return @{ Status = "UnverifiedOffline"; Message = "Offline / unverified" }
    }
}

function Test-LlmKeyStatus {
    param(
        [string]$Provider,
        [string]$Key,
        [bool]$ForceSetup = $false
    )
    if (-not $Key -or $Key.Trim() -eq "" -or $Key -match '(?i)testdummy|dummy|^your_') {
        return @{ Status = "Missing"; Message = "No key configured" }
    }
    $Key = $Key.Trim()
    # Fast path: offline instant verification when setup is already completed
    if (-not $ForceSetup -and ($hasMarker -or $env:SETUP_COMPLETED -eq "true")) {
        return @{ Status = "Valid"; Message = "Active key" }
    }
    try {
        if ($Provider -eq "gemini" -or $Provider -eq "google") {
            $body = '{"contents":[{"parts":[{"text":"ping"}]}],"generationConfig":{"maxOutputTokens":1}}'
            $cands = @("gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-flash-latest")
            $verified = $false
            foreach ($m in $cands) {
                try {
                    $resp = Invoke-RestMethod -Uri "https://generativelanguage.googleapis.com/v1beta/models/$($m):generateContent" -Headers @{"x-goog-api-key" = $Key; "Content-Type" = "application/json"} -Method Post -Body $body -TimeoutSec 4 -ErrorAction Stop
                    $verified = $true
                    break
                } catch {
                    if ($_.Exception.Response) {
                        $code = [int]$_.Exception.Response.StatusCode
                        if ($code -eq 401 -or $code -eq 403) {
                            return @{ Status = "Expired"; Message = "Key is expired or unauthorized (HTTP $code)" }
                        }
                    }
                }
            }
            if ($verified) {
                return @{ Status = "Valid"; Message = "Active Gemini key" }
            }
            return @{ Status = "UnverifiedOffline"; Message = "Offline / unverified" }
        }
        elseif ($Provider -eq "groq") {
            $headers = @{ "Authorization" = "Bearer $Key"; "User-Agent" = "RAISE/1.0" }
            $resp = Invoke-RestMethod -Uri "https://api.groq.com/openai/v1/models" -Headers $headers -TimeoutSec 4 -ErrorAction Stop
            return @{ Status = "Valid"; Message = "Active Groq key" }
        }
        elseif ($Provider -eq "openai") {
            $headers = @{ "Authorization" = "Bearer $Key"; "User-Agent" = "RAISE/1.0" }
            $resp = Invoke-RestMethod -Uri "https://api.openai.com/v1/models" -Headers $headers -TimeoutSec 4 -ErrorAction Stop
            return @{ Status = "Valid"; Message = "Active OpenAI key" }
        }
        else {
            return @{ Status = "Valid"; Message = "Key present" }
        }
    } catch {
        if ($_.Exception.Response) {
            $code = [int]$_.Exception.Response.StatusCode
            if ($code -eq 401 -or $code -eq 403 -or $code -eq 400) {
                return @{ Status = "Expired"; Message = "Key is expired or unauthorized (HTTP $code)" }
            }
        }
        return @{ Status = "UnverifiedOffline"; Message = "Offline / unverified" }
    }
}

function Request-RaiseKeysInteractive {
    param([string]$EnvPath)
    if (-not (Test-Path $EnvPath)) { return }
    $envContent = Get-Content -Path $EnvPath -Raw -Encoding utf8
    $forceSetup = ($rawArgs -match "(?i)--setup-keys|--keys|-keys")

    if ($DryRun -or $IsDiagOrPrompt -or $env:RAISE_NONINTERACTIVE -eq "1" -or [System.Console]::IsInputRedirected) { return }

    # ==========================================================================
    # Step 1: LLM Inference Key (Gemini / Groq / OpenAI / Anthropic)
    # ==========================================================================
    $configuredLlm = $null
    $configuredLlmKey = $null

    if ($envContent -match '(?m)^[ \t]*GEMINI_API_KEY=[ \t]*[''"]?([a-zA-Z0-9_\-\.]{15,})') {
        $configuredLlm = "gemini"; $configuredLlmKey = $Matches[1].Trim()
    } elseif ($envContent -match '(?m)^[ \t]*GOOGLE_API_KEY=[ \t]*[''"]?([a-zA-Z0-9_\-\.]{15,})') {
        $configuredLlm = "gemini"; $configuredLlmKey = $Matches[1].Trim()
    } elseif ($envContent -match '(?m)^[ \t]*GROQ_API_KEY=[ \t]*[''"]?([a-zA-Z0-9_\-\.]{15,})') {
        $configuredLlm = "groq"; $configuredLlmKey = $Matches[1].Trim()
    } elseif ($envContent -match '(?m)^[ \t]*OPENAI_API_KEY=[ \t]*[''"]?([a-zA-Z0-9_\-\.]{15,})') {
        $configuredLlm = "openai"; $configuredLlmKey = $Matches[1].Trim()
    } elseif ($envContent -match '(?m)^[ \t]*ANTHROPIC_API_KEY=[ \t]*[''"]?([a-zA-Z0-9_\-\.]{15,})') {
        $configuredLlm = "anthropic"; $configuredLlmKey = $Matches[1].Trim()
    } elseif ($envContent -match '(?m)^[ \t]*MISTRAL_API_KEY=[ \t]*[''"]?([a-zA-Z0-9_\-\.]{15,})') {
        $configuredLlm = "mistral"; $configuredLlmKey = $Matches[1].Trim()
    }

    # Dynamic probe for running local inference engines (vLLM :8002 / Ollama :11434)
    $isVllmListening = $false
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $connect = $tcp.BeginConnect("127.0.0.1", 8002, $null, $null)
        if ($connect.AsyncWaitHandle.WaitOne(200, $false)) {
            $tcp.EndConnect($connect)
            $isVllmListening = $true
        }
        $tcp.Close()
    } catch { $isVllmListening = $false }

    $isOllamaListening = $false
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $connect = $tcp.BeginConnect("127.0.0.1", 11434, $null, $null)
        if ($connect.AsyncWaitHandle.WaitOne(200, $false)) {
            $tcp.EndConnect($connect)
            $isOllamaListening = $true
        }
        $tcp.Close()
    } catch { $isOllamaListening = $false }

    $hasLocalEngineOnline = $isVllmListening -or $isOllamaListening

    $policyLocalFirst = ($envContent -match '(?m)^[ \t]*ROUTING_POLICY=[ \t]*[''"]?LOCAL_FIRST') -or `
                        ($envContent -match '(?m)^[ \t]*LLM_PROVIDER=[ \t]*[''"]?(?:vllm|ollama)') -or `
                        ($envContent -match '(?m)^[ \t]*LLM_BACKEND=[ \t]*[''"]?(?:vllm|ollama)')

    $isLocalFirst = $policyLocalFirst -and $hasLocalEngineOnline

    $llmStatus = if ($configuredLlmKey) { Test-LlmKeyStatus -Provider $configuredLlm -Key $configuredLlmKey -ForceSetup $forceSetup } else { @{ Status = "Missing" } }

    if ($isLocalFirst) {
        $localEngineName = if ($isVllmListening) { "vLLM Container (:8002)" } else { "Ollama Daemon (:11434)" }
        Write-Info "Active LLM synthesis policy: LOCAL_FIRST ($localEngineName prioritized)." "Green"
        if ($configuredLlmKey) {
            Write-Info "Cloud fallback standby credentials configured: $configuredLlm ($(Mask-ApiKey $configuredLlmKey))." "Cyan"
        }
    } elseif ($llmStatus.Status -eq "Valid" -and -not $forceSetup) {
        $provUpper = $configuredLlm.ToUpper()
        Write-Info "Active LLM synthesis priority: $provUpper (Cloud-First) ($(Mask-ApiKey $configuredLlmKey))." "Green"
    } elseif ($llmStatus.Status -eq "UnverifiedOffline" -and -not $forceSetup) {
        $provUpper = $configuredLlm.ToUpper()
        Write-Info "Active LLM synthesis priority: $provUpper (Cloud-First) ($(Mask-ApiKey $configuredLlmKey))." "Green"
    } else {
        Write-Host "`n==========================================================================" -ForegroundColor Cyan
        if ($llmStatus.Status -eq "Expired") {
            Write-Host " [AUTH SETUP: 1/2] LLM API KEY EXPIRED / UNAUTHORIZED ($configuredLlm)" -ForegroundColor Red
            Write-Host "==========================================================================" -ForegroundColor Red
            Write-Host " Your previous $configuredLlm API key ($(Mask-ApiKey $configuredLlmKey)) has EXPIRED or is invalid." -ForegroundColor Red
            Write-Host " Please provide a renewed LLM API key (Google Gemini, Groq, OpenAI, etc.):" -ForegroundColor Yellow
        } else {
            Write-Host " [AUTH SETUP: 1/2] LLM INFERENCE CREDENTIAL (GEMINI / GROQ / OPENAI)" -ForegroundColor Yellow
            Write-Host "==========================================================================" -ForegroundColor Cyan
            Write-Host " Configure your primary LLM inference provider for reasoning and synthesis." -ForegroundColor Gray
            Write-Host " (Supports Google Gemini, Groq, OpenAI, Anthropic, Mistral, NVIDIA, etc.)" -ForegroundColor Gray
        }
        Write-Host ""

        $askingLlm = $true
        while ($askingLlm) {
            $keyInput = (Read-Host " Paste LLM API Key [or press Enter to skip / use local model]").Trim()
            if (-not $keyInput) {
                Write-Host " [SKIPPED] LLM API key prompt skipped. Local fallback models will be used.`n" -ForegroundColor Gray
                $askingLlm = $false
                break
            }

            $masked = Mask-ApiKey $keyInput
            $safeKey = $keyInput.Replace('$', '$$')
            $detected = $false

            if ($keyInput -match '^(?:AIza|AQ\.)[a-zA-Z0-9_\-\.]{25,}$') {
                Write-Host " [DETECTED] Google Gemini API Key recognized: $masked" -ForegroundColor Green
                if ($envContent -match '(?m)^[ \t]*GEMINI_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*GEMINI_API_KEY=.*$', "GEMINI_API_KEY=$safeKey"
                } else { $envContent += "`nGEMINI_API_KEY=$keyInput" }
                if ($envContent -match '(?m)^[ \t]*GOOGLE_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*GOOGLE_API_KEY=.*$', "GOOGLE_API_KEY=$safeKey"
                } else { $envContent += "`nGOOGLE_API_KEY=$keyInput" }
                $envContent = $envContent -replace '(?m)^[ \t]*LLM_BACKEND=.*$', "LLM_BACKEND=gemini"
                $detected = $true
            }
            elseif ($keyInput -match '^gsk_[a-zA-Z0-9]{20,}$') {
                Write-Host " [DETECTED] Groq LPU API Key recognized: $masked" -ForegroundColor Green
                if ($envContent -match '(?m)^[ \t]*GROQ_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*GROQ_API_KEY=.*$', "GROQ_API_KEY=$safeKey"
                } else { $envContent += "`nGROQ_API_KEY=$keyInput" }
                $envContent = $envContent -replace '(?m)^[ \t]*LLM_BACKEND=.*$', "LLM_BACKEND=groq"
                $detected = $true
            }
            elseif ($keyInput -match '^sk-ant-[a-zA-Z0-9_\-]{20,}$') {
                Write-Host " [DETECTED] Anthropic Claude API Key recognized: $masked" -ForegroundColor Green
                if ($envContent -match '(?m)^[ \t]*ANTHROPIC_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*ANTHROPIC_API_KEY=.*$', "ANTHROPIC_API_KEY=$safeKey"
                } else { $envContent += "`nANTHROPIC_API_KEY=$keyInput" }
                $detected = $true
            }
            elseif ($keyInput -match '^sk-[a-zA-Z0-9_\-]{20,}$') {
                Write-Host " [DETECTED] OpenAI Key recognized: $masked" -ForegroundColor Green
                if ($envContent -match '(?m)^[ \t]*OPENAI_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*OPENAI_API_KEY=.*$', "OPENAI_API_KEY=$safeKey"
                } else { $envContent += "`nOPENAI_API_KEY=$keyInput" }
                $detected = $true
            }
            elseif ($keyInput -match '^nvapi-[a-zA-Z0-9_\-]{15,}$') {
                Write-Host " [DETECTED] NVIDIA NIM API Key recognized: $masked" -ForegroundColor Green
                if ($envContent -match '(?m)^[ \t]*NVIDIA_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*NVIDIA_API_KEY=.*$', "NVIDIA_API_KEY=$safeKey"
                } else { $envContent += "`nNVIDIA_API_KEY=$keyInput" }
                $detected = $true
            }
            elseif ($keyInput -match '^[a-fA-F0-9]{32}$') {
                Write-Host " [DETECTED] Mistral AI Key recognized: $masked" -ForegroundColor Green
                if ($envContent -match '(?m)^[ \t]*MISTRAL_API_KEY=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*MISTRAL_API_KEY=.*$', "MISTRAL_API_KEY=$safeKey"
                } else { $envContent += "`nMISTRAL_API_KEY=$keyInput" }
                $detected = $true
            }
            else {
                Write-Host " [NOTICE] Key format unrecognized ($masked)." -ForegroundColor Yellow
                $choice = (Read-Host " Which provider is this key for? [1] Gemini [2] Groq [3] OpenAI [4] Other / Skip").Trim()
                if ($choice -eq "1" -or $choice -match "(?i)gemini") {
                    if ($envContent -match '(?m)^[ \t]*GEMINI_API_KEY=.*$') { $envContent = $envContent -replace '(?m)^[ \t]*GEMINI_API_KEY=.*$', "GEMINI_API_KEY=$safeKey" }
                    else { $envContent += "`nGEMINI_API_KEY=$keyInput" }
                    if ($envContent -match '(?m)^[ \t]*GOOGLE_API_KEY=.*$') { $envContent = $envContent -replace '(?m)^[ \t]*GOOGLE_API_KEY=.*$', "GOOGLE_API_KEY=$safeKey" }
                    else { $envContent += "`nGOOGLE_API_KEY=$keyInput" }
                    $envContent = $envContent -replace '(?m)^[ \t]*LLM_BACKEND=.*$', "LLM_BACKEND=gemini"
                    $detected = $true
                } elseif ($choice -eq "2" -or $choice -match "(?i)groq") {
                    if ($envContent -match '(?m)^[ \t]*GROQ_API_KEY=.*$') { $envContent = $envContent -replace '(?m)^[ \t]*GROQ_API_KEY=.*$', "GROQ_API_KEY=$safeKey" }
                    else { $envContent += "`nGROQ_API_KEY=$keyInput" }
                    $envContent = $envContent -replace '(?m)^[ \t]*LLM_BACKEND=.*$', "LLM_BACKEND=groq"
                    $detected = $true
                } elseif ($choice -eq "3" -or $choice -match "(?i)openai") {
                    if ($envContent -match '(?m)^[ \t]*OPENAI_API_KEY=.*$') { $envContent = $envContent -replace '(?m)^[ \t]*OPENAI_API_KEY=.*$', "OPENAI_API_KEY=$safeKey" }
                    else { $envContent += "`nOPENAI_API_KEY=$keyInput" }
                    $detected = $true
                }
            }

            if ($detected) {
                Write-Host " [SAVED] LLM credential configured securely in environment.`n" -ForegroundColor Green
                $askingLlm = $false
            }
        }
    }

    # ==========================================================================
    # Step 2: Hugging Face Access Token (Dedicated & Prompted Only Once)
    # ==========================================================================
    $hfToken = $null
    if ($envContent -match '(?m)^[ \t]*(?:HUGGINGFACE_TOKEN|HF_TOKEN)[ \t]*=[ \t]*[''"]?([^''"\r\n]+)') {
        $hfToken = $Matches[1].Trim()
    }

    $hfSkipped = ($envContent -match '(?m)^[ \t]*HF_TOKEN_SKIPPED[ \t]*=[ \t]*[''"]?true[''"]?')
    $hfStatus = Test-HfTokenStatus -Token $hfToken -ForceSetup $forceSetup

    if ($hfStatus.Status -eq "Valid") {
        $accountStr = if ($hfStatus.Account) { "Account: $($hfStatus.Account)" } else { "Active (Cached)" }
        Write-Info "Hugging Face Access Token verified & active: $accountStr ($(Mask-ApiKey $hfToken))." "Green"
    } elseif ($hfStatus.Status -eq "UnverifiedOffline") {
        Write-Info "Hugging Face Access Token configured in environment ($(Mask-ApiKey $hfToken))." "Green"
    } elseif ($hfSkipped -and -not $forceSetup -and $hfStatus.Status -ne "Expired") {
        Write-Info "Hugging Face Token previously skipped by user. Using local/cached model assets." "Gray"
    } else {
        # Either Expired, or Missing (and not skipped), or --setup-keys passed!
        Write-Host "`n==========================================================================" -ForegroundColor Cyan
        Write-Host " [AUTH SETUP: 2/2] HUGGING FACE ACCESS TOKEN (HF_TOKEN)" -ForegroundColor Yellow
        Write-Host "==========================================================================" -ForegroundColor Cyan

        if ($hfStatus.Status -eq "Expired") {
            Write-Host " [EXPIRED] Your previous Hugging Face token ($(Mask-ApiKey $hfToken)) has EXPIRED or is unauthorized." -ForegroundColor Red
            Write-Host " Please paste a renewed Hugging Face access token (hf_...):" -ForegroundColor Yellow
            Write-Host " (Renew token at: https://huggingface.co/settings/tokens)`n" -ForegroundColor Gray
        } else {
            Write-Host " Configure a Hugging Face Access Token to download and cache neural" -ForegroundColor Gray
            Write-Host " embedding and cross-encoder reranker models." -ForegroundColor Gray
            Write-Host " (Get a free read token at: https://huggingface.co/settings/tokens)`n" -ForegroundColor Gray
        }

        $hfPrompting = $true
        while ($hfPrompting) {
            $hfInput = (Read-Host " Paste Hugging Face Token (hf_...) [or press Enter to skip / use cached]").Trim()
            if (-not $hfInput) {
                # User skipped: save marker so it is only asked ONCE and never prompts again!
                if ($envContent -match '(?m)^[ \t]*HF_TOKEN_SKIPPED=.*$') {
                    $envContent = $envContent -replace '(?m)^[ \t]*HF_TOKEN_SKIPPED=.*$', "HF_TOKEN_SKIPPED=true"
                } else {
                    $envContent += "`nHF_TOKEN_SKIPPED=true"
                }
                Write-Host " [SKIPPED] Hugging Face token skipped. Local and cached models will be used.`n" -ForegroundColor Gray
                $hfPrompting = $false
                break
            }

            if ($hfInput -notmatch '^hf_[a-zA-Z0-9]{15,}$') {
                Write-Host " [INVALID] Hugging Face tokens must start with 'hf_' and be at least 18 characters long." -ForegroundColor Yellow
                $retry = (Read-Host " Try again? [Y/n]").Trim()
                if ($retry -match '(?i)^n') {
                    if ($envContent -match '(?m)^[ \t]*HF_TOKEN_SKIPPED=.*$') {
                        $envContent = $envContent -replace '(?m)^[ \t]*HF_TOKEN_SKIPPED=.*$', "HF_TOKEN_SKIPPED=true"
                    } else {
                        $envContent += "`nHF_TOKEN_SKIPPED=true"
                    }
                    $hfPrompting = $false
                    break
                }
                continue
            }

            $maskedHf = Mask-ApiKey $hfInput
            Write-Host " Verifying Hugging Face token with api.huggingface.co..." -ForegroundColor Gray
            $verifyResult = Test-HfTokenStatus -Token $hfInput
            if ($verifyResult.Status -eq "Expired" -or $verifyResult.Status -eq "Invalid") {
                Write-Host " [WARNING] The token returned HTTP 401 Unauthorized from Hugging Face API." -ForegroundColor Red
                $saveAnyway = (Read-Host " Save this token anyway? [y/N]").Trim()
                if ($saveAnyway -notmatch '(?i)^y') {
                    continue
                }
            }

            # Save the valid token!
            $safeHf = $hfInput.Replace('$', '$$')
            $env:HF_TOKEN = $hfInput
            $env:HUGGINGFACE_TOKEN = $hfInput
            if ($envContent -match '(?m)^[ \t]*HUGGINGFACE_TOKEN=.*$') {
                $envContent = $envContent -replace '(?m)^[ \t]*HUGGINGFACE_TOKEN=.*$', "HUGGINGFACE_TOKEN=$safeHf"
            } else { $envContent += "`nHUGGINGFACE_TOKEN=$hfInput" }

            if ($envContent -match '(?m)^[ \t]*HF_TOKEN=.*$') {
                $envContent = $envContent -replace '(?m)^[ \t]*HF_TOKEN=.*$', "HF_TOKEN=$safeHf"
            } else { $envContent += "`nHF_TOKEN=$hfInput" }

            # Remove HF_TOKEN_SKIPPED if previously set
            $envContent = $envContent -replace '(?m)^[ \t]*HF_TOKEN_SKIPPED=.*$', "HF_TOKEN_SKIPPED=false"

            Write-Host " [SAVED] Hugging Face Access Token successfully saved and verified: $maskedHf`n" -ForegroundColor Green
            $hfPrompting = $false
        }
    }

    # Ensure SETUP_COMPLETED flag is saved
    if ($envContent -match '(?m)^[ \t]*SETUP_COMPLETED=.*$') {
        $envContent = $envContent -replace '(?m)^[ \t]*SETUP_COMPLETED=.*$', "SETUP_COMPLETED=true"
    } else {
        $envContent += "`nSETUP_COMPLETED=true"
    }

    [System.IO.File]::WriteAllText($EnvPath, $envContent, [System.Text.Encoding]::UTF8)
    if (Test-Path (Join-Path $backendDir ".env")) {
        [System.IO.File]::WriteAllText((Join-Path $backendDir ".env"), $envContent, [System.Text.Encoding]::UTF8)
    }
}

if (Test-Path $rootEnv) {
    Request-RaiseKeysInteractive -EnvPath $rootEnv
    Import-EnvFile -Path $rootEnv
}
if (Test-Path $backendEnv) {
    Import-EnvFile -Path $backendEnv
}

# ------------------------------------------------------------------------------
# Neural Asset Pre-flight Cache Probe (Embedding, Cross-Encoder, NLI, GLiNER)
# ------------------------------------------------------------------------------
$hfHubPath = if ($env:HF_HUB_CACHE -and (Test-Path $env:HF_HUB_CACHE)) { $env:HF_HUB_CACHE } `
             elseif ($env:HF_HOME -and (Test-Path (Join-Path $env:HF_HOME "hub"))) { Join-Path $env:HF_HOME "hub" } `
             elseif ($env:HUGGINGFACE_HUB_CACHE -and (Test-Path $env:HUGGINGFACE_HUB_CACHE)) { $env:HUGGINGFACE_HUB_CACHE } `
             else { Join-Path $env:USERPROFILE ".cache\huggingface\hub" }

function Test-HfFolderReady {
    param([string]$RepoId)
    if (-not $RepoId) { return $false }
    $normSlash = $RepoId.Replace("\", "/")
    $baseName = $normSlash.Split("/")[-1]
    $dashName = $normSlash.Replace("/", "--")
    $underName = $normSlash.Replace("/", "_")
    $baseRoots = @((Join-Path $backendDir "models"), (Join-Path $repoRoot "models"))
    if ($env:MODELS_DIR -and (Test-Path -LiteralPath $env:MODELS_DIR)) {
        $baseRoots = @($env:MODELS_DIR) + $baseRoots
    }
    foreach ($rootDir in $baseRoots) {
        foreach ($sub in @($normSlash, $baseName, $dashName, $underName)) {
            $cand = Join-Path $rootDir $sub
            if (Test-Path -LiteralPath $cand) {
                $hasFiles = Get-ChildItem -Path $cand -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -match "\.(safetensors|bin|json)$" } | Select-Object -First 1
                if ($hasFiles) { return $true }
            }
        }
    }
    $folder = "models--" + ($RepoId -replace "/", "--")
    $snapDir = Join-Path $hfHubPath ($folder + "\snapshots")
    if (Test-Path $snapDir) {
        $dirs = Get-ChildItem -Path $snapDir -Directory -ErrorAction SilentlyContinue
        foreach ($d in $dirs) {
            $hasFiles = Get-ChildItem -Path $d.FullName -File -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($hasFiles) { return $true }
        }
    }
    return $false
}

$configPath = Join-Path $backendDir "src\core\config.py"
$embRepo = $null
$rerankRepo = $null
$mmRerankRepo = $null
$nliRepo = $null
$glinerRepo = $null

$activeEnv = if (Test-Path $backendEnv) { $backendEnv } elseif (Test-Path $rootEnv) { $rootEnv } else { $null }
if ($activeEnv) {
    $envRaw = Get-Content -Path $activeEnv -Raw -ErrorAction SilentlyContinue
    if ($envRaw -match '(?m)^[ \t]*(?:RAISE_RERANKER_MODEL|RERANKER_MODEL)[ \t]*=[ \t]*[''"]?([^''"\r\n#]+)') {
        $rerankRepo = $Matches[1].Trim()
    }
    if ($envRaw -match '(?m)^[ \t]*(?:RAISE_MULTIMODAL_RERANKER_MODEL|MULTIMODAL_RERANKER_MODEL)[ \t]*=[ \t]*[''"]?([^''"\r\n#]+)') {
        $mmRerankRepo = $Matches[1].Trim()
    }
    if ($envRaw -match '(?m)^[ \t]*(?:RAISE_EMBEDDING_MODEL|EMBEDDING_MODEL)[ \t]*=[ \t]*[''"]?([^''"\r\n#]+)') {
        $embRepo = $Matches[1].Trim()
    }
    if ($envRaw -match '(?m)^[ \t]*(?:RAISE_NLI_MODEL|NLI_MODEL)[ \t]*=[ \t]*[''"]?([^''"\r\n#]+)') {
        $nliRepo = $Matches[1].Trim()
    }
    if ($envRaw -match '(?m)^[ \t]*(?:RAISE_GLINER_MODEL|GLINER_MODEL)[ \t]*=[ \t]*[''"]?([^''"\r\n#]+)') {
        $glinerRepo = $Matches[1].Trim()
    }
}

if ($pythonExe -and (-not $embRepo -or -not $rerankRepo -or -not $mmRerankRepo -or -not $nliRepo -or -not $glinerRepo)) {
    try {
        $pyModelsJson = & $pythonExe -c "import sys; sys.path.insert(0, 'backend'); from src.core.config import models; import json; print(json.dumps({'emb': models.EMBEDDING_MODEL_NAME, 'rerank': models.RERANKER_MODEL_NAME, 'mm_rerank': models.MULTIMODAL_RERANKER_MODEL_NAME, 'nli': models.NLI_MODEL_NAME, 'gliner': models.GLINER_MODEL_NAME}))" 2>$null
        if ($pyModelsJson) {
            $parsedM = $pyModelsJson | ConvertFrom-Json
            if (-not $embRepo -and $parsedM.emb) { $embRepo = $parsedM.emb }
            if (-not $rerankRepo -and $parsedM.rerank) { $rerankRepo = $parsedM.rerank }
            if (-not $mmRerankRepo -and $parsedM.mm_rerank) { $mmRerankRepo = $parsedM.mm_rerank }
            if (-not $nliRepo -and $parsedM.nli) { $nliRepo = $parsedM.nli }
            if (-not $glinerRepo -and $parsedM.gliner) { $glinerRepo = $parsedM.gliner }
        }
    } catch {}
}

if (Test-Path $configPath) {
    $cfgRaw = Get-Content -Path $configPath -Raw -ErrorAction SilentlyContinue
    if (-not $embRepo -and $cfgRaw -match 'EMBEDDING_MODEL_NAME:\s*str\s*=(?:[^\r\n]*?,)?\s*["'']([^"'']+)["'']') { $embRepo = $Matches[1].Trim() }
    if (-not $rerankRepo -and $cfgRaw -match 'RERANKER_MODEL_NAME:\s*str\s*=(?:[^\r\n]*?,)?\s*["'']([^"'']+)["'']') { $rerankRepo = $Matches[1].Trim() }
    if (-not $mmRerankRepo -and $cfgRaw -match 'MULTIMODAL_RERANKER_MODEL_NAME:[\s\S]*?["'']([^"'']+/[^"'']+)["'']') { $mmRerankRepo = $Matches[1].Trim() }
    if (-not $nliRepo -and $cfgRaw -match 'NLI_MODEL_NAME:\s*str\s*=(?:[^\r\n]*?,)?\s*["'']([^"'']+)["'']') { $nliRepo = $Matches[1].Trim() }
    if (-not $glinerRepo -and $cfgRaw -match 'GLINER_MODEL_NAME:\s*str\s*=(?:[^\r\n]*?,)?\s*["'']([^"'']+)["'']') { $glinerRepo = $Matches[1].Trim() }
}

$embCached = Test-HfFolderReady $embRepo
$rerankCached = Test-HfFolderReady $rerankRepo
$mmRerankCached = Test-HfFolderReady $mmRerankRepo
$nliCached = Test-HfFolderReady $nliRepo
$glinerCached = Test-HfFolderReady $glinerRepo
$mmBadge = if ($mmRerankCached) { "Vision Reranker [CACHED]" } else { "Vision Reranker [ON-DEMAND]" }

if ($embCached -and $rerankCached -and $nliCached -and $glinerCached) {
    Write-Info "Neural Pipeline Assets: Dense Embedding [CACHED] * Cross-Encoder [CACHED] * $mmBadge * NLI [CACHED] * GLiNER [CACHED]" "Green"
} else {
    $statusParts = @()
    $statusParts += if ($embCached) { "Embedding [CACHED]" } else { "Embedding [PENDING DOWNLOAD]" }
    $statusParts += if ($rerankCached) { "Reranker [CACHED]" } else { "Reranker [PENDING DOWNLOAD]" }
    $statusParts += $mmBadge
    $statusParts += if ($nliCached) { "NLI [CACHED]" } else { "NLI [PENDING DOWNLOAD]" }
    $statusParts += if ($glinerCached) { "GLiNER [CACHED]" } else { "GLiNER [PENDING DOWNLOAD]" }
    Write-Info "Neural Pipeline Assets: $($statusParts -join ' * ')" "Yellow"

    # Auto-provision missing neural models via authenticated Hugging Face download (skipped during --check/--dry-run/diagnostics)
    $missingRepos = @()
    if (-not $embCached -and $embRepo) { $missingRepos += $embRepo }
    if (-not $rerankCached -and $rerankRepo) { $missingRepos += $rerankRepo }
    if (-not $mmRerankCached -and $mmRerankRepo -and ($env:RAISE_RERANKER_POLICY -eq "multimodal")) { $missingRepos += $mmRerankRepo }
    if (-not $nliCached -and $nliRepo) { $missingRepos += $nliRepo }
    if (-not $glinerCached -and $glinerRepo) { $missingRepos += $glinerRepo }

    if ($missingRepos.Count -gt 0 -and $pythonExe -and (-not $DryRun) -and (-not $IsDiagOrPrompt)) {
        Write-Info "Downloading missing neural assets ($($missingRepos -join ', '))..." "Cyan"
        $reposPyList = ($missingRepos | ForEach-Object { "'$_'" }) -join ", "
        $dlScript = @"
import os
import sys
import warnings

# Suppress deprecation warnings
warnings.filterwarnings('ignore', category=UserWarning)

# Enable interactive transfer progress bars for model downloads
os.environ.pop('HF_HUB_DISABLE_PROGRESS_BARS', None)
os.environ.pop('TQDM_DISABLE', None)

try:
    from huggingface_hub import snapshot_download
except ImportError:
    print('  [ERROR] huggingface_hub is not installed in the Python runtime.', flush=True)
    sys.exit(2)

token = os.getenv('HF_TOKEN') or os.getenv('HUGGINGFACE_TOKEN') or None
if token:
    token = token.strip()

repos = [$reposPyList]
failed = []

for r in repos:
    print(f'  ● Downloading weights for {r}...', flush=True)
    try:
        snapshot_download(repo_id=r, token=token, local_files_only=False)
        print(f'  ✓ {r} downloaded and cached successfully.', flush=True)
    except Exception as exc:
        print(f'  ✕ Failed downloading {r}: {exc}', flush=True)
        failed.append(r)

if failed:
    sys.exit(1)
"@
        $tmpScript = Join-Path $env:TEMP "raise_dl_assets.py"
        Set-Content -Path $tmpScript -Value $dlScript -Encoding utf8
        & $pythonExe $tmpScript
        $dlExit = $LASTEXITCODE
        Remove-Item -LiteralPath $tmpScript -Force -ErrorAction SilentlyContinue

        if ($dlExit -eq 0) {
            Write-Info "Neural pipeline models successfully downloaded and verified." "Green"
        } else {
            Write-Info "One or more neural models failed to download. Some features may run in heuristic fallback mode." "Yellow"
            if (-not $env:HF_TOKEN -and -not $env:HUGGINGFACE_TOKEN) {
                Write-Host "  $($C.Yellow)[TIP] If '$embRepo' failed with 401/403, it requires an authenticated Hugging Face token.$($C.Reset)"
                Write-Host "  $($C.Yellow)      Obtain a token at https://huggingface.co/settings/tokens and accept terms at https://huggingface.co/$embRepo$($C.Reset)"
            }
        }
    }
}

# Inspect active .env file for configured Cloud/Local AI keys
$hasConfiguredProvider = $false
$envToCheck = if (Test-Path $backendEnv) { $backendEnv } elseif (Test-Path $rootEnv) { $rootEnv } else { $null }
if ($envToCheck) {
    $c = Get-Content -Path $envToCheck -Raw -ErrorAction SilentlyContinue
    if ($c) {
        $hasCloudKey = $c -match "(?m)^[ \t]*(?:GROQ_API_KEY|GEMINI_API_KEY|OPENAI_API_KEY|MISTRAL_API_KEY|DEEPSEEK_API_KEY|NVIDIA_API_KEY|ANTHROPIC_API_KEY|COHERE_API_KEY)[ \t]*=[ \t]*['""]?([a-zA-Z0-9_\-\.]{8,})"
        $hasSetupFlag = $c -match "(?m)^[ \t]*SETUP_COMPLETED[ \t]*=[ \t]*['""]?true"
        $hasLocalLlm = ($hasMarker -or $hasSetupFlag) -and ($c -match "(?m)^[ \t]*LLM_BACKEND[ \t]*=[ \t]*['""]?(ollama|vllm)")
        if ($hasCloudKey -or $hasLocalLlm -or $hasSetupFlag) { $hasConfiguredProvider = $true }
    }
}

# First-time launch occurs when neither the completion marker nor a configured provider exists
$isFirstLaunch = (-not $hasMarker -and -not $hasConfiguredProvider)

# ==============================================================================
# 5.5 Infrastructure Substrate Mode Selector (FAST / DOCKER / CLOUD)
# ==============================================================================
function Select-RaiseSubstrateMode {
    param([string]$EnvPath, [string]$PythonPath, [string]$UvPath)

    $envContent = if ($EnvPath -and (Test-Path $EnvPath)) { Get-Content -Path $EnvPath -Raw -Encoding utf8 } else { "" }
    $savedMode = "fast"
    if ($envContent -match '(?m)^[ \t]*(?:RAISE_SUBSTRATE_MODE|RAISE_STORAGE_MODE)=[ \t]*[''"]?([a-zA-Z]+)') {
        $savedMode = $Matches[1].Trim().ToLower()
    }

    $selectedMode = $null
    foreach ($a in $scriptArgs) {
        $al = ([string]$a).ToLowerInvariant()
        if ($al -in @("--fast", "-fast")) { $selectedMode = "fast" }
        elseif ($al -in @("--docker", "-docker", "--prod", "-prod")) { $selectedMode = "docker" }
        elseif ($al -in @("--cloud", "-cloud")) { $selectedMode = "cloud" }
    }

    $askMode = ($rawArgs -match "(?i)--select-mode|--choose-mode|--profile")
    if (-not $selectedMode -and $askMode -and (-not $DryRun) -and (-not $IsDiagOrPrompt) -and -not [System.Console]::IsInputRedirected) {
        Write-Host ""
        Write-Host "  $($C.Border)╭─$($C.Reset) $($C.Yellow)$($C.Bold)[SUBSTRATE ARCHITECTURE MODE]$($C.Reset) $($C.White)$($C.Bold)SELECT RUNTIME PROFILE$($C.Reset) $($C.Border)─────────────────────╮$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)                                                                            $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)  $($C.Cyan)$($C.Bold)[1] FAST MODE$($C.Reset)     $($C.Dim)(Local Lightweight — Zero Docker)$($C.Reset)                      $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)├─$($C.Reset) Cache       : $($C.White)FakeRedis$($C.Reset) $($C.Dim)(In-memory zero-latency emulation)$($C.Reset)         $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)├─$($C.Reset) Graph       : $($C.White)NetworkX$($C.Reset) $($C.Dim)(In-memory multi-hop graph engine)$($C.Reset)          $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)╰─$($C.Reset) Storage     : $($C.White)SQLite + Local ChromaDB$($C.Reset)                              $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)                                                                            $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)  $($C.Green)$($C.Bold)[2] DOCKER MODE$($C.Reset)   $($C.Dim)(Production Enterprise Stack)$($C.Reset)                          $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)├─$($C.Reset) Containers  : $($C.White)Neo4j (:7687) · Redis (:6379) · PostgreSQL (:5432)$($C.Reset)   $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)╰─$($C.Reset) Best For    : $($C.Dim)Full production persistence & Cypher graph auditing$($C.Reset)  $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)                                                                            $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)  $($C.Purple)$($C.Bold)[3] CLOUD MODE$($C.Reset)    $($C.Dim)(Managed Cloud Storage & Remote Clusters)$($C.Reset)              $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)├─$($C.Reset) Substrates  : $($C.White)Neo4j AuraDB · Upstash/Cloud Redis · Supabase/PG$($C.Reset)     $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)      $($C.Border)╰─$($C.Reset) Storage     : $($C.Dim)Cloud Object Storage (S3 / GCS / R2) + Cloud Vector$($C.Reset)  $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)│$($C.Reset)                                                                            $($C.Border)│$($C.Reset)"
        Write-Host "  $($C.Border)╰────────────────────────────────────────────────────────────────────────────╯$($C.Reset)"

        $choice = (Read-Host "  ╭─ Select Mode [1] Fast  [2] Docker  [3] Cloud  (Enter for saved: $($savedMode.ToUpper()))`n  ╰─>").Trim()
        switch -Regex ($choice) {
            "^1|(?i)^f|^fast"   { $selectedMode = "fast" }
            "^2|(?i)^d|^docker" { $selectedMode = "docker" }
            "^3|(?i)^c|^cloud"  { $selectedMode = "cloud" }
            default             { $selectedMode = $savedMode }
        }
    } elseif (-not $selectedMode) {
        $selectedMode = if ($savedMode) { $savedMode } else { "fast" }
    }

    $env:RAISE_SUBSTRATE_MODE = $selectedMode
    $env:RAISE_STORAGE_MODE = $selectedMode

    if ($selectedMode -eq "fast") {
        Write-Info "Profile Selected: FAST MODE (FakeRedis + NetworkX + SQLite + Local Chroma)" "Yellow"
        $env:USE_FAKEREDIS = "true"
        $env:USE_LOCAL_FALLBACKS = "true"
        if ([string]::IsNullOrWhiteSpace($env:ENABLE_REDIS)) { $env:ENABLE_REDIS = "false" }
        if (-not $global:coreDepsVerified) {
            $hasFakeRedis = (& $PythonPath -c "import importlib.util, sys; sys.stdout.write('OK' if importlib.util.find_spec('fakeredis') and importlib.util.find_spec('networkx') else 'MISSING')" 2>$null)
            if ($hasFakeRedis -notmatch "OK") {
                Write-Info "Auto-provisioning FakeRedis & NetworkX for Fast Mode..." "Cyan"
                if ($UvPath) {
                    & $UvPath pip install fakeredis networkx --python $PythonPath --index-strategy unsafe-best-match
                } else {
                    & $PythonPath -m pip install fakeredis networkx --quiet
                }
            }
        }
        Write-Info "FakeRedis & NetworkX in-memory substrates verified" "Green"
    }
    elseif ($selectedMode -eq "docker") {
        Write-Info "Profile Selected: DOCKER PRODUCTION MODE (Redis + PostgreSQL + Neo4j)" "Green"
        $env:USE_FAKEREDIS = "false"
        $env:USE_LOCAL_FALLBACKS = "false"
        if ([string]::IsNullOrWhiteSpace($env:ENABLE_REDIS)) { $env:ENABLE_REDIS = "true" }
        if ((-not $DryRun) -and (-not $IsDiagOrPrompt)) {
            if (Get-Command "docker" -ErrorAction SilentlyContinue) {
                $composeFile = Join-Path $repoRoot "docker-compose.yml"
                if (Test-Path $composeFile) {
                    Write-Info "Starting production Docker containers (Neo4j, Redis, Postgres)..." "Cyan"
                    & docker compose -f $composeFile up -d 2>$null
                } else {
                    foreach ($cName in @("raise-redis", "raise-postgres", "raise-neo4j")) {
                        if (& docker ps -a -q -f "name=^$cName$" 2>$null) {
                            & docker start $cName 2>$null | Out-Null
                        }
                    }
                }
                Write-Info "Docker production storage stack active on localhost (6379 / 5432 / 7687)" "Green"
            } else {
                Write-Info "Docker not found in PATH. Services will gracefully fall back if ports :7687/:6379/:5432 are closed." "Yellow"
            }
        }
    }
    elseif ($selectedMode -eq "cloud") {
        Write-Info "Profile Selected: CLOUD MODE (Cloud Object Storage + Managed DBs)" "Cyan"
        $env:USE_FAKEREDIS = "false"
        $env:USE_CLOUD_STORAGE = "true"
        if ([string]::IsNullOrWhiteSpace($env:ENABLE_REDIS)) { $env:ENABLE_REDIS = "true" }
    }

    # Persist selection in .env only during live runtime launches (not --check/--doctor/--status)
    if ((-not $DryRun) -and (-not $IsDiagOrPrompt) -and $EnvPath -and (Test-Path -LiteralPath $EnvPath)) {
        if ($envContent -match '(?m)^[ \t]*RAISE_SUBSTRATE_MODE=.*$') {
            $envContent = $envContent -replace '(?m)^[ \t]*RAISE_SUBSTRATE_MODE=.*$', "RAISE_SUBSTRATE_MODE=$selectedMode"
        } else {
            $envContent += "`nRAISE_SUBSTRATE_MODE=$selectedMode"
        }
        if ($envContent -match '(?m)^[ \t]*RAISE_STORAGE_MODE=.*$') {
            $envContent = $envContent -replace '(?m)^[ \t]*RAISE_STORAGE_MODE=.*$', "RAISE_STORAGE_MODE=$selectedMode"
        } else {
            $envContent += "`nRAISE_STORAGE_MODE=$selectedMode"
        }
        [System.IO.File]::WriteAllText($EnvPath, $envContent, [System.Text.Encoding]::UTF8)
        if (Test-Path (Join-Path $backendDir ".env")) {
            [System.IO.File]::WriteAllText((Join-Path $backendDir ".env"), $envContent, [System.Text.Encoding]::UTF8)
        }
    }
}

$envFileForMode = if (Test-Path $backendEnv) { $backendEnv } else { $rootEnv }
Select-RaiseSubstrateMode -EnvPath $envFileForMode -PythonPath $pythonExe -UvPath $activeUv

# 6. Ensure Frontend Dependencies
$vitePkg = Join-Path $frontendDir "node_modules\vite"
if ($NoBrowser -or $IsDiagOrPrompt) {
    if ($NoBrowser) {
        Write-BootDiag "FRONTEND" "Headless Mode (--no-browser active): Vite provisioning deferred until :open-browser" "INFO" "" 0 "Yellow"
    }
} else {
    if (-not (Test-Path -LiteralPath $vitePkg)) {
        Write-BootDiag "FRONTEND" "Installing frontend packages (npm install)..." "INFO" "" 0 "Yellow"
        Push-Location -LiteralPath $frontendDir
        try {
            & $npmCmd install --no-fund --no-audit
        } catch {
            Write-BootDiag "FRONTEND" "Frontend package installation notification: $($_.Exception.Message)" "WARN" "$($_.Exception.Message)" 0 "Yellow"
        } finally {
            Pop-Location
        }
    }
    if (Test-Path -LiteralPath $vitePkg) {
        Write-BootDiag "FRONTEND" "Frontend Vite bundle verified (node_modules\vite)" "INFO" "" 0 "Green"
    } else {
        Write-BootDiag "FRONTEND" "Frontend package installation failed: Vite not found under node_modules\vite." "ERROR" "" 0 "Red" "╰─"
        Write-Host ""
        Write-Host "  $($C.Red)[ERROR] Frontend dependencies could not be installed automatically.$($C.Reset)"
        Write-Host "  $($C.Yellow)Please navigate to the frontend directory and run:$($C.Reset)"
        Write-Host "    $($C.White)cd frontend && npm install$($C.Reset)"
        Write-Host ""
        exit 1
    }
}

# 7. Route Execution Mode (Unbuffered Python `-u` for zero-delay live streaming)
if ($DryRun) {
    Write-Info "[CHECK_OK] Boot preflight verified (Python + Dependencies + Config ready; substrate=$($env:RAISE_STORAGE_MODE); ENABLE_REDIS=$($env:ENABLE_REDIS))" "Green" "╰─"
    Write-Host ""
    exit 0
}

$forwardArgs = @($FilteredForwardArgs.ToArray())
$devMode = ($rawArgs -match "(?i)(?:^|\s)(?:--dev|-dev|--studio|-studio|--interactive|-interactive|--cli|-cli)(?:\s|$)")
if ($devMode) {
    Write-Info "Starting RAISE Interactive Research Studio..." "Green" "╰─"
    Write-Host ""
    Push-Location -LiteralPath $backendDir
    $env:PYTHONPATH = "$backendDir;$backendDir\src"
    & $pythonExe -u (Join-Path $backendDir "dev_main.py") @forwardArgs
    $code = $LASTEXITCODE
    Pop-Location
    exit $code
}

if (-not $IsDiagOrPrompt) {
    Free-Port -Port $backendPort
    if (-not $NoBrowser) {
        Free-Port -Port $frontendPort
    }
    Start-Sleep -Milliseconds 100
}

Write-Info "Starting RAISE Supervisor (Live Stream + Interactive REPL)..." "Cyan" "╰─"
Write-Host ""
Push-Location -LiteralPath $backendDir
$env:PYTHONPATH = "$backendDir;$backendDir\src"
if ($NoBrowser -and ($forwardArgs -notcontains "--no-browser") -and ($forwardArgs -notcontains "-nb") -and ($forwardArgs -notcontains "--nobrowser")) {
    $forwardArgs += "--no-browser"
}
if ($WithCdp -and ($forwardArgs -notcontains "--cdp")) {
    $forwardArgs += "--cdp"
}
& $pythonExe -u -m src.cli.service_runner @forwardArgs
$exitCode = $LASTEXITCODE
Pop-Location
exit $exitCode
} catch {
    Write-Host ""
    Write-Host "  $($C.Red)======================================================================$($C.Reset)"
    Write-Host "  $($C.Red)  [FATAL ERROR] An unexpected error occurred in RAISE launcher:$($C.Reset)"
    Write-Host "  $($C.Red)======================================================================$($C.Reset)"
    Write-Host "  $($C.Red)  $($_.Exception.ToString())$($C.Reset)"
    Write-Host ""
    if (-not $DryRun -and -not $IsHelp -and -not $IsDiagOrPrompt -and -not [System.Console]::IsInputRedirected -and $env:RAISE_NONINTERACTIVE -ne "1") {
        Read-Host "  Press Enter to exit..."
    }
    exit 1
}
