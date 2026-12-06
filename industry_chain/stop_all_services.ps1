# KG-Ledger stop script: kill listeners on service ports only (no collateral python kills)
$ports = 8009, 8010, 8012, 8013, 8020
foreach ($p in $ports) {
    Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
}
Write-Host "KG-Ledger services stopped (8009/8010/8012/8013/8020)."
