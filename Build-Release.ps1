param(
    [string]$Version = "7.0.0",
    [string]$ReleaseType = "major",
    [switch]$Urgent = $false,
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cleanVer = $Version.TrimStart("v", "V")
$tag = "v$cleanVer"
$targetDir = if ($OutDir) { $OutDir } else { Join-Path $root "dist\$tag" }
$workDir = Join-Path $root "build\release-$tag"

New-Item -ItemType Directory -Force -Path $targetDir, $workDir | Out-Null

# 1. Build standalone Windows Portable EXE (entry: launcher.py) directly into $targetDir
Write-Host "[1/4] Building WirelessUP.exe ($tag)..."
& py -3 -m PyInstaller `
    --onefile --noconsole --clean `
    --name WirelessUP `
    --distpath $targetDir `
    --workpath $workDir `
    --specpath $workDir `
    --add-data "$root\ui.html;." `
    --hidden-import WirelessUP `
    --hidden-import patcher `
    --hidden-import splash_win `
    --hidden-import transfer `
    --hidden-import updater `
    --hidden-import win_native `
    --hidden-import drop_ring `
    --hidden-import drop_ring_gfx `
    --hidden-import tray_win `
    --hidden-import qr_svg `
    --hidden-import usb_bridge `
    --hidden-import discovery `
    --hidden-import tkinter `
    --hidden-import tkinter.filedialog `
    "$root\launcher.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

# 2. Build & sign Android APK (with bundled assets/ui/index.html)
Write-Host "[2/4] Building WirelessUP-Android.apk ($tag)..."
& powershell -NoProfile -ExecutionPolicy Bypass -File "$root\android-app\build-apk.ps1"
if ($LASTEXITCODE -ne 0) { throw "Android APK build failed" }
Copy-Item -Force "$root\dist\WirelessUP-Android.apk" (Join-Path $targetDir "WirelessUP-Android.apk")

# 3. Build deterministic PC & Android Hot-Patch ZIP bundles
Write-Host "[3/4] Packaging pc-patch-$tag.zip and android-patch-$tag.zip..."
$urgentFlag = if ($Urgent) { "True" } else { "False" }
$pyPack = @"
import pathlib, sys
sys.path.insert(0, r'$root')
import patcher
out = pathlib.Path(r'$targetDir')
pc_res = patcher.build_pc_patch_zip(
    pathlib.Path(r'$root'),
    out / 'pc-patch-$tag.zip',
    version='$cleanVer',
    release_type='$ReleaseType',
    urgent=$urgentFlag,
)
and_res = patcher.build_android_patch_zip(
    pathlib.Path(r'$root') / 'android-app' / 'assets' / 'ui',
    out / 'android-patch-$tag.zip',
    version='$cleanVer',
    release_type='$ReleaseType',
    urgent=$urgentFlag,
)
print('PC patch:', pc_res['name'], pc_res['size'], 'bytes')
print('Android patch:', and_res['name'], and_res['size'], 'bytes')
"@
$pyPack | py -3 -
if ($LASTEXITCODE -ne 0) { throw "Patch ZIP packaging failed" }

# 4. Generate SHA256SUMS.txt for all 4 release assets
Write-Host "[4/4] Computing SHA-256 checksums..."
$assets = @(
    "WirelessUP.exe",
    "WirelessUP-Android.apk",
    "pc-patch-$tag.zip",
    "android-patch-$tag.zip"
)
$lines = @()
foreach ($a in $assets) {
    $fp = Join-Path $targetDir $a
    if (-not (Test-Path $fp)) { throw "Missing asset: $fp" }
    $hash = (Get-FileHash -Algorithm SHA256 -Path $fp).Hash.ToLowerInvariant()
    $sizeKb = [Math]::Round((Get-Item $fp).Length / 1024.0, 1)
    $lines += "$hash  $a"
    Write-Host ("  {0}  {1} ({2} KB)" -f $hash, $a, $sizeKb)
}
$sumPath = Join-Path $targetDir "SHA256SUMS.txt"
[System.IO.File]::WriteAllText($sumPath, ($lines -join "`n") + "`n", (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Release bundle ready in: $targetDir"
