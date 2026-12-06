# KG-Ledger all-services launcher (idempotent): windowless detached processes.
# Processes have NO console window and survive VS/terminal/session close.
# Stop only via stop_all_services.ps1 or Task Manager.
# Paths parameterized: $PSScriptRoot = industry_chain, $repo = repo root.
$ErrorActionPreference = "SilentlyContinue"
$root = $PSScriptRoot
$repo = Split-Path $PSScriptRoot -Parent
$env:PYTHONPATH = "$repo\third_party\foundry-ontology-open;$repo\src;$root\src"
$py = "$repo\.venv\Scripts\python.exe"
$logs = "$root\output\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Start-IfFree([int]$port, [string]$name, [string[]]$svcArgs) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        Write-Host "$name :$port already running, skipped."
        return
    }
    Start-Process -FilePath $py -ArgumentList $svcArgs -WorkingDirectory $root `
        -WindowStyle Hidden -RedirectStandardOutput "$logs\$name.out.log" `
        -RedirectStandardError "$logs\$name.err.log"
    Write-Host "$name :$port started."
}

Start-IfFree 8009 "portal_8009" @("serve_portal.py", "--port", "8009")
Start-IfFree 8010 "kb_8010" @("-u", "serve_kb.py", "--port", "8010", "--dual-stack")
Start-IfFree 8012 "query_8012" @("-u", "serve_query.py", "--port", "8012", "--dual-stack")
Start-IfFree 8013 "review_8013" @("-u", "serve_review.py", "--port", "8013", "--dual-stack")

# Graduation WB mock service (8020, prebuilt Rust binary, vendor/api_mock dataset)
# --host 0.0.0.0: bind all NICs so LAN peers can reach it via host LAN IP
$wbRoot = "$repo\Ref\wb-financial-workbench\workbench"
$wbExe = "$wbRoot\target\debug\wb-mock.exe"
if ((Test-Path $wbExe) -and -not (Get-NetTCPConnection -LocalPort 8020 -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $wbExe -WorkingDirectory $wbRoot `
        -ArgumentList "--port 8020 --host 0.0.0.0 --api-mock vendor/api_mock --vault research-vault" `
        -WindowStyle Hidden -RedirectStandardOutput "$wbRoot\wb-mock.out.log" `
        -RedirectStandardError "$wbRoot\wb-mock.err.log"
    Write-Host "wb-mock :8020 started (0.0.0.0, LAN accessible)."
}

# Self-healing watchdog: resident loop, checks every 5 min, relaunches on gap (single instance)
$wdRunning = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*watch_services.ps1*" }
if (-not $wdRunning) {
    Start-Process -FilePath "powershell" `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\watch_services.ps1`"" `
        -WindowStyle Hidden
    Write-Host "watchdog started."
}
