# FinancialWB_V1.0 packager: WB source + latest mock dataset
# Excludes: target/ (build artifacts), wb-data/ (runtime state), .git, old zips
$ErrorActionPreference = 'Stop'
$root = 'D:\Code\KG-Ledger'
$stage = Join-Path $root 'Ref\_pkg_stage'
$dest = Join-Path $stage 'FinancialWB_V1.0'
Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $dest | Out-Null

# 1. repo source (no build artifacts / runtime state)
robocopy "$root\Ref\wb-financial-workbench" $dest /E /XD target wb-data .git /XF "*.zip" | Out-Null

# 2. latest mock dataset overlaid onto both copies (spec dir + mock vendor dir)
robocopy "$root\Ref\testdata\api_mock" "$dest\Ref+Fun+MockData\api_mock" /E | Out-Null
robocopy "$root\Ref\testdata\api_mock" "$dest\workbench\vendor\api_mock" /E | Out-Null

# 3. mandatory privacy scan before zipping (zero findings required)
& "$root\.venv\Scripts\python.exe" "$root\Ref\testdata\api_mock\check_privacy.py" $dest
if ($LASTEXITCODE -ne 0) { Write-Error "Privacy scan failed; aborting"; exit 1 }

# 4. compress to project root
$zip = "$root\FinancialWB_V1.0.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "$dest\*" -DestinationPath $zip -CompressionLevel Optimal
Remove-Item -Recurse -Force $stage
Get-Item $zip | Select-Object Name, @{N='SizeMB';E={[math]::Round($_.Length/1MB,1)}}
