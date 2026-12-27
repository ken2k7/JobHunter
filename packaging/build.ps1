# Builds the installers on Windows: one for each program, and one with both for a single laptop. Run it from any folder:
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
# It needs uv, Node.js 22 and Inno Setup 6. The result is in dist\installers.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)

function Invoke-Step([string] $Title, [scriptblock] $Command) {
    Write-Host "== $Title"
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Title did not work." }
}

$inno = @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $inno) { throw 'Inno Setup 6 is missing. Install it from https://jrsoftware.org/isdl.php.' }

New-Item -ItemType Directory -Force build, dist\installers | Out-Null

# Windows 10 can need this small program from Microsoft. Only a file signed by Microsoft is used.
$webview = 'build\MicrosoftEdgeWebview2Setup.exe'
if (-not (Test-Path $webview)) {
    Invoke-WebRequest -UseBasicParsing 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $webview
}
$signature = Get-AuthenticodeSignature $webview
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
    Remove-Item $webview
    throw 'The WebView2 setup is not signed by Microsoft.'
}

Invoke-Step 'Install the parts of the interface' { npm --prefix ui ci }
Invoke-Step 'Build the interface' { npm --prefix ui run build }

# Each program is built from its own environment, so Dad's cannot contain the worker's libraries.
$before = $env:UV_PROJECT_ENVIRONMENT
foreach ($part in 'app', 'worker') {
    $env:UV_PROJECT_ENVIRONMENT = "build\env-$part"
    Invoke-Step "Install the parts of the $part" { uv sync --locked --extra $part }
    Invoke-Step "Package the $part" {
        uv run --no-sync pyinstaller --noconfirm --log-level WARN --workpath "build\work-$part" "packaging\$part.spec"
    }
}
$env:UV_PROJECT_ENVIRONMENT = 'build\env-app'
$version = uv run --no-sync python -c 'import jobhelper; print(jobhelper.__version__)'
$env:UV_PROJECT_ENVIRONMENT = $before

foreach ($part in 'app', 'worker', 'complete') {
    Invoke-Step "Make the installer of the $part" { & $inno /Qp "/DVersion=$version" "packaging\installer\$part.iss" }
}

# Exactly what a release on GitHub needs. The app looks for these two names when it updates itself.
$release = 'dist\installers\release'
New-Item -ItemType Directory -Force $release | Out-Null
Copy-Item "dist\installers\JobHelper-OneLaptop-Setup-$version.exe" "$release\Install-Job-Helper.exe"
'{0}  Install-Job-Helper.exe' -f (Get-FileHash "$release\Install-Job-Helper.exe" -Algorithm SHA256).Hash.ToLower() |
    Set-Content "$release\SHA256SUMS.txt"

Get-ChildItem dist\installers\*.exe | ForEach-Object {
    '{0}  {1}' -f (Get-FileHash $_ -Algorithm SHA256).Hash.ToLower(), $_.Name
} | Set-Content dist\installers\SHA256SUMS.txt
Get-Content dist\installers\SHA256SUMS.txt
