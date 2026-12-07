$ErrorActionPreference = "Continue"
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projRoot = Split-Path -Parent $appDir
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "D:\Android" }
$bt = Join-Path $sdk "build-tools\34.0.0"
$androidJar = Join-Path $sdk "platforms\android-34\android.jar"
$outDir = Join-Path $projRoot "dist"
$build = Join-Path $appDir "build"

if (Test-Path $build) { Remove-Item -Recurse -Force $build }
New-Item -ItemType Directory -Force -Path "$build\res_flat", "$build\gen", "$build\classes", "$build\dex", $outDir | Out-Null

# 1. Compile & link resources with aapt2
& "$bt\aapt2.exe" compile --dir "$appDir\res" -o "$build\res.zip"
if ($LASTEXITCODE -ne 0) { throw "aapt2 compile failed" }
& "$bt\aapt2.exe" link -o "$build\unsigned.apk" -I $androidJar --manifest "$appDir\AndroidManifest.xml" --java "$build\gen" -A "$appDir\assets" --auto-add-overlay "$build\res.zip"
if ($LASTEXITCODE -ne 0) { throw "aapt2 link failed" }

# 2. Compile Java 8 bytecode (maximum R8/d8 & Android 8..14+ compatibility)
$javaFiles = @(Get-ChildItem -Recurse -Filter "*.java" "$appDir\src", "$build\gen" | ForEach-Object { $_.FullName })
& javac --release 8 -encoding UTF-8 -cp $androidJar -d "$build\classes" $javaFiles
if ($LASTEXITCODE -ne 0) { throw "javac failed" }

# 3. Convert class files to Dalvik DEX (min-api 26 -> Android 8..14+)
$classFiles = @(Get-ChildItem -Recurse -Filter "*.class" "$build\classes" | ForEach-Object { $_.FullName })
& "$bt\d8.bat" --min-api 26 --lib $androidJar --output "$build\dex" $classFiles
if ($LASTEXITCODE -ne 0) { throw "d8 failed" }

# 4. Pack classes.dex into APK
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open("$build\unsigned.apk", "Update")
[System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$build\dex\classes.dex", "classes.dex", "NoCompression") | Out-Null
$zip.Dispose()

# 5. Align & sign (v1+v2+v3 for Android 10/11/12/13/14+)
$aligned = "$build\aligned.apk"
& "$bt\zipalign.exe" -f -p 4 "$build\unsigned.apk" $aligned
if ($LASTEXITCODE -ne 0) { throw "zipalign failed" }

$keystore = Join-Path $appDir "wirelessup-debug.jks"
if (-not (Test-Path $keystore)) {
    & keytool -genkeypair -keystore $keystore -storepass wirelessup -keypass wirelessup -alias wirelessup -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Lana Auburnwood, O=WirelessUP, C=ID"
    if ($LASTEXITCODE -ne 0) { throw "keytool failed" }
}

$finalApk = Join-Path $outDir "WirelessUP-Android.apk"
& "$bt\apksigner.bat" sign --ks $keystore --ks-pass pass:wirelessup --key-pass pass:wirelessup --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true --v4-signing-enabled false --out $finalApk $aligned
if ($LASTEXITCODE -ne 0) { throw "apksigner sign failed" }
& "$bt\apksigner.bat" verify --print-certs $finalApk
if ($LASTEXITCODE -ne 0) { throw "apksigner verify failed" }
Write-Host "Built APK: $finalApk"
