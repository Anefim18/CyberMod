param([string]$InnoCompiler, [switch]$ApplicationOnly)

$ErrorActionPreference = 'Stop'
$product = 'CyberMod Desktop'
$versionLine = Select-String -LiteralPath (Join-Path $PSScriptRoot 'main.py') -Pattern '^APP_VERSION = "([0-9.]+)"$'
$version = $versionLine.Matches[0].Groups[1].Value
$project = Split-Path -Parent $PSScriptRoot
$work = Join-Path $project '.work'
$payload = Join-Path $work 'payload'
$release = Join-Path $project 'Release'
$assetCache = Join-Path $work 'downloads'

function Get-VerifiedAsset($name, $sha256) {
    $path = Join-Path $assetCache $name
    if (-not (Test-Path -LiteralPath $path) -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $sha256) {
        Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/ip7z/7zip/releases/download/26.06/$name" -OutFile $path
        if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $sha256) { throw "Checksum mismatch for $name" }
    }
    return $path
}

Push-Location -LiteralPath $PSScriptRoot
try {
    & python -m PyInstaller --noconfirm --onedir --windowed --name $product --icon (Join-Path $PSScriptRoot 'cybermod.ico') `
        --add-data "$(Join-Path $PSScriptRoot 'cybermod.png');." `
        --add-data "$(Join-Path $PSScriptRoot 'neon_backdrop.png');." `
        --add-data "$(Join-Path $PSScriptRoot 'neon_header.png');." `
        --exclude-module tkinterweb --exclude-module tkinterweb_tkhtml `
        --copy-metadata pillow --exclude-module PIL.AvifImagePlugin --exclude-module PIL._avif `
        --exclude-module av --exclude-module cv2 --exclude-module numpy --exclude-module pygame `
        --exclude-module pythonnet --exclude-module clr --exclude-module imageio --exclude-module scipy `
        --distpath $payload --workpath (Join-Path $work 'pyinstaller') --specpath $work main.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
} finally {
    Pop-Location
}

$extractor = (Get-Command '7z.exe' -ErrorAction SilentlyContinue).Source
if (-not $extractor) { $extractor = Join-Path $env:ProgramFiles '7-Zip\7z.exe' }
if (-not (Test-Path -LiteralPath $extractor -PathType Leaf)) { throw 'Install 7-Zip on the build PC.' }
New-Item -ItemType Directory -Path $assetCache -Force | Out-Null
$archive = Get-VerifiedAsset '7z2606-x64.exe' '9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec'
$archiveSource = Get-VerifiedAsset '7z2606-src.tar.xz' 'a4e374c8f864f51df48c2cfd0e1413ec3b2ea030deae852d6a655402ebb61ac4'
$vendor = Join-Path (Join-Path $payload $product) '_internal\7zip'
New-Item -ItemType Directory -Path $vendor -Force | Out-Null
& $extractor e $archive "-o$vendor" '-y' '7z.exe' '7z.dll' 'License.txt'
if ($LASTEXITCODE -ne 0) { throw 'Could not extract the official 7-Zip console files.' }
foreach ($name in @('7z.exe', '7z.dll', 'License.txt')) {
    if (-not (Test-Path -LiteralPath (Join-Path $vendor $name) -PathType Leaf)) { throw "Missing 7-Zip component: $name" }
}
Copy-Item -LiteralPath $archiveSource -Destination $vendor

if ($ApplicationOnly) { return }
if (-not $InnoCompiler) {
    $candidates = @(
        (Join-Path $work 'Inno\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 7\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 7\ISCC.exe')
    )
    $InnoCompiler = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $InnoCompiler) { throw 'Pass the path to ISCC.exe with -InnoCompiler.' }
New-Item -ItemType Directory -Path $release -Force | Out-Null
& $InnoCompiler "/DReleaseVersion=$version" "/DPayloadDir=$(Join-Path $payload $product)" "/O$release" (Join-Path $PSScriptRoot 'setup.iss')
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed.' }
$installer = Join-Path $release 'Setup.exe'
$hash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath (Join-Path $release 'SHA256.txt') -Encoding ascii -Value "$hash  $(Split-Path -Leaf $installer)"
