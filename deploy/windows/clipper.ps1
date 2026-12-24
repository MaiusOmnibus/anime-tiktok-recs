# Sets Clipper up on first use, then starts it. Needs no administrator rights, except for Microsoft's C++ runtime if it is missing.
# Programs go to %LOCALAPPDATA%\Clipper, your videos and clips to %USERPROFILE%\Clipper. Deleting those two folders removes everything.
param([switch]$SetupOnly)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$app = "$env:LOCALAPPDATA\Clipper"
if (-not $env:CLIPPER_HOME) { $env:CLIPPER_HOME = "$env:USERPROFILE\Clipper" }
$env:CLIPPER_MODELS = "$app\models"
$env:UV_CACHE_DIR = "$app\cache"
$env:UV_PYTHON_INSTALL_DIR = "$app\python"
$env:PYTHONUTF8 = "1"
$env:PATH = "$app\tools;$env:PATH"
$py = "$app\venv\Scripts\python.exe"
New-Item -ItemType Directory -Force "$app\tools", $env:CLIPPER_HOME | Out-Null
Set-Location $root

function Run($what, $exe, $list) {
    & $exe @list
    if ($LASTEXITCODE -ne 0) { throw "$what did not work (code $LASTEXITCODE)" }
}
function Fetch($name, $url, $sha, $files) {
    if (-not ($files | Where-Object { -not (Test-Path "$app\tools\$_") })) { return }
    Write-Host "Downloading $name..."
    $zip = "$app\$name.zip"; $dir = "$app\$name-unpacked"
    Invoke-WebRequest $url -OutFile $zip -UseBasicParsing
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) { Remove-Item $zip; throw "The download of $name is damaged. Start Clipper again." }
    Expand-Archive $zip $dir -Force
    foreach ($f in $files) { Get-ChildItem $dir -Recurse -Filter $f | Select-Object -First 1 | Copy-Item -Destination "$app\tools" -Force }
    Remove-Item $zip, $dir -Recurse -Force
}

try {
    $running = try { (Invoke-WebRequest "http://127.0.0.1:8420/healthz" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { $false }
    if ($running -and -not $SetupOnly) {
        Write-Host "Clipper is already running."
        Start-Process "http://localhost:8420"
        exit 0
    }
    $want = (Get-FileHash "$root\deploy\requirements.lock" -Algorithm SHA256).Hash
    $have = if (Test-Path "$app\ready.txt") { (Get-Content "$app\ready.txt" -Raw).Trim() } else { "" }
    if ($want -ne $have) {
        Write-Host "Setting up Clipper. This happens once and downloads about 2 GB. Please leave this window open."
        $free = (Get-PSDrive $app.Substring(0, 1)).Free / 1GB
        if ($free -lt 8) { throw "Clipper needs 8 GB of free space, and only $([math]::Round($free, 1)) GB is left." }
        if (-not [Environment]::Is64BitOperatingSystem) { throw "Clipper needs 64-bit Windows." }
        if (-not (Test-Path "$env:SystemRoot\System32\msvcp140.dll") -or -not (Test-Path "$env:SystemRoot\System32\vcruntime140_1.dll")) {
            Write-Host "Installing Microsoft's C++ runtime. Windows asks for your permission."
            Invoke-WebRequest "https://aka.ms/vs/17/release/vc_redist.x64.exe" -OutFile "$app\vc_redist.exe" -UseBasicParsing
            if ((Get-AuthenticodeSignature "$app\vc_redist.exe").SignerCertificate.Subject -notmatch "O=Microsoft Corporation") { throw "The C++ runtime is not signed by Microsoft." }
            $p = Start-Process "$app\vc_redist.exe" "/install /passive /norestart" -Wait -PassThru
            if ($p.ExitCode -notin 0, 1638, 3010) { throw "The C++ runtime could not be installed (code $($p.ExitCode))." }
            Remove-Item "$app\vc_redist.exe"
        }
        Fetch "uv" "https://github.com/astral-sh/uv/releases/download/0.9.0/uv-x86_64-pc-windows-msvc.zip" "4bad2c47dafb52ad774072fb7a260e5c9f3dbf73441658db1128eb2aec5818eb" @("uv.exe")
        Fetch "ffmpeg" "https://github.com/GyanD/codexffmpeg/releases/download/7.1.1/ffmpeg-7.1.1-essentials_build.zip" "04861d3339c5ebe38b56c19a15cf2c0cc97f5de4fa8910e4d47e5e6404e4a2d4" @("ffmpeg.exe", "ffprobe.exe")
        Write-Host "Installing Python and the video tools..."
        Run "Installing Python" "$app\tools\uv.exe" @("venv", "--quiet", "--clear", "--managed-python", "--python", "3.13", "$app\venv")
        Run "Installing the packages" "$app\tools\uv.exe" @("pip", "install", "--quiet", "--python", $py, "-r", "$root\deploy\requirements.lock")
        Write-Host "Downloading the speech and face models..."
        Run "Downloading the models" $py @("-m", "clipper", "models")
        Remove-Item $env:UV_CACHE_DIR -Recurse -Force -ErrorAction SilentlyContinue
        Set-Content "$app\ready.txt" $want
        Write-Host "Setup is complete."
    }
    if ($SetupOnly) { exit 0 }

    $link = "$([Environment]::GetFolderPath('Startup'))\Clipper.lnk"
    if (-not (Test-Path "$app\asked.txt") -and -not $env:CLIPPER_PASSWORD) {
        Run "Saving the password" $py @("-m", "clipper", "password")
        $auto = (Read-Host "Start Clipper by itself whenever you sign in to Windows? (y/n)") -match "^\s*y"
        Set-Content "$app\asked.txt" "$auto"
    }
    if ((Test-Path "$app\asked.txt") -and (Get-Content "$app\asked.txt" -Raw).Trim() -eq "True") {
        $s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)       # written each time, in case the folder was moved
        $s.TargetPath = "$root\Start Clipper.bat"; $s.WorkingDirectory = $root; $s.WindowStyle = 7
        $s.Save()
    }
    $list = @("-m", "clipper", "serve", "--host", "home")
    if (-not $env:CI) { $list += "--open" }
    Run "Clipper" $py $list
} catch {
    Write-Host ""
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
