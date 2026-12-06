# KG-Ledger watchdog: every 5 min check service ports, relaunch if down;
# hourly intraday announcement round; trading-hours spike detection.
# NOTE: keep this file ASCII-only (PowerShell 5.1 parses non-ASCII files as ANSI and breaks).
# Paths parameterized: $PSScriptRoot = industry_chain, $repo = repo root.
$ErrorActionPreference = "SilentlyContinue"
$launcher = "$PSScriptRoot\run_all_services.ps1"
$log = "$PSScriptRoot\output\logs\watchdog.log"
$repo = Split-Path $PSScriptRoot -Parent
$py = "$repo\.venv\Scripts\python.exe"

while ($true) {
    $dead = @()
    foreach ($p in 8009, 8010, 8012, 8013, 8020) {
        if (-not (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue)) {
            $dead += $p
        }
    }
    if ($dead.Count -gt 0) {
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $log -Value "$ts gap found: ports $($dead -join ',') -> relaunch" -Encoding UTF8
        powershell -NoProfile -ExecutionPolicy Bypass -File $launcher
    }

    # Hourly intraday round (announcement light pipeline; dedup via state file)
    $state = "$PSScriptRoot\output\logs\watchdog_state.json"
    $lastHour = -1
    if (Test-Path $state) {
        $lastHour = (ConvertFrom-Json (Get-Content $state)).lastHour
    }
    $hourNow = (Get-Date).Hour
    if ($hourNow -ne $lastHour -and $hourNow -ge 7 -and $hourNow -le 22) {
        $out = & $py "$PSScriptRoot\run_intraday.py" 2>&1 | Out-String
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Add-Content -Path $log -Value "$ts intraday round (hour=$hourNow): $out" -Encoding UTF8
        @{ lastHour = $hourNow } | ConvertTo-Json | Set-Content $state
    }

    # Spike check (trading hours only: 09:30-11:30 / 13:00-15:00, once per ticker per day)
    $hhmm = (Get-Date).ToString("HHmm")
    if (($hhmm -ge "0930" -and $hhmm -le "1130") -or ($hhmm -ge "1300" -and $hhmm -le "1500")) {
        & $py "$PSScriptRoot\spike_check.py" | Out-Null
    }

    Start-Sleep -Seconds 300
}
