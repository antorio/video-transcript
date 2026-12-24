# Downloads uv, which installs Python and the packages, into .tools next to start.bat. Nothing else on the computer changes.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # the progress bar makes the download many times slower
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$version = '0.14.0'
$sha256 = '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'
$tools = Join-Path (Split-Path $PSScriptRoot) '.tools'
$zip = Join-Path $tools 'uv.zip'

New-Item -ItemType Directory -Force $tools | Out-Null
Invoke-WebRequest -UseBasicParsing "https://github.com/astral-sh/uv/releases/download/$version/uv-x86_64-pc-windows-msvc.zip" -OutFile $zip
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha256) {
    Remove-Item $zip
    throw 'The checksum of the uv download is wrong.'
}
$new = Join-Path $tools 'new'
Expand-Archive $zip $new -Force
Move-Item (Get-ChildItem $new -Recurse -Filter uv.exe).FullName (Join-Path $tools 'uv.exe') -Force
Remove-Item $zip, $new -Recurse
