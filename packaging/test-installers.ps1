# Installs both programs like a normal user, uses them, and removes them again.
# Only for a computer without Job Helper, such as the one of GitHub Actions.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)

function Confirm-That([bool] $Condition, [string] $What) {
    if (-not $Condition) { throw "Not right: $What" }
    Write-Host "ok  $What"
}

# What the programs and Windows know, when something does not happen.
function Show-State {
    Get-Process JobHelper* -ErrorAction SilentlyContinue | Format-Table Id, ProcessName, Responding, MainWindowTitle | Out-String | Write-Host
    Get-ChildItem $env:LOCALAPPDATA\JobHelper*\logs\*.log | ForEach-Object { Write-Host $_.Name; Get-Content $_ -Tail 30 | Write-Host }
    Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Level = 2 } -MaxEvents 3 -ErrorAction SilentlyContinue | Format-List TimeCreated, Message | Out-String | Write-Host
}

function Wait-For([scriptblock] $Condition, [string] $What, [int] $Seconds = 60) {
    $limit = (Get-Date).AddSeconds($Seconds)
    while (-not (& $Condition)) {
        if ((Get-Date) -gt $limit) {
            Show-State
            throw "This did not happen in $Seconds seconds: $What"
        }
        Start-Sleep -Milliseconds 300
    }
    Write-Host "ok  $What"
}

$programs = Join-Path $env:LOCALAPPDATA 'Programs'
$menu = [Environment]::GetFolderPath('Programs')
$documents = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Job Helper'
$data = Join-Path $env:LOCALAPPDATA 'JobHelper'
$link = 'HKCU:\Software\Classes\jobhelper\shell\open\command'
$start = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$both = @(
    @{ Title = 'Job Helper'; Program = 'JobHelper' },
    @{ Title = 'Job Helper Worker'; Program = 'JobHelperWorker' }
)
Confirm-That (-not (Test-Path $data)) 'this computer has no data of Job Helper'
Confirm-That (-not (Test-Path $documents)) 'and no files of it'

foreach ($one in $both) {
    $setup = (Get-ChildItem "dist\installers\$($one.Program)-Setup-*.exe" | Select-Object -First 1).FullName
    # A "basic user" has no administrator rights, also when the account has them.
    runas.exe /trustlevel:0x20000 "`"$setup`" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART"
    $folder = Join-Path $programs $one.Title
    $exe = Join-Path $folder "$($one.Program).exe"
    Wait-For { (Test-Path "$folder\unins000.exe") -and -not (Get-Process "$($one.Program)-Setup*" -ErrorAction SilentlyContinue) } "$($one.Title) is installed without administrator rights" 240
    Confirm-That (Test-Path $exe) 'its program is there'
    Confirm-That (Test-Path (Join-Path $menu "$($one.Title).lnk")) 'it is in the Start menu'
    Confirm-That ((Get-Item $exe).VersionInfo.ProductName -eq $one.Title) 'its details have the right name'
}
$app = Join-Path $programs 'Job Helper\JobHelper.exe'
$worker = Join-Path $programs 'Job Helper Worker\JobHelperWorker.exe'

Write-Host '== What is inside'
foreach ($part in 'jobspy', 'pandas', 'numpy', 'playwright') {
    Confirm-That (-not (Test-Path (Join-Path $programs "Job Helper\_internal\$part"))) "Dad's program has no $part"
}
foreach ($exe in $app, $worker) {
    $report = Join-Path $env:TEMP 'doctor.txt'
    $done = Start-Process $exe -ArgumentList 'doctor' -RedirectStandardOutput $report -Wait -PassThru
    Get-Content $report
    if ($done.ExitCode -ne 0) {
        Get-ChildItem $env:LOCALAPPDATA\JobHelper*\logs\*.log | Get-Content | Select-Object -Last 40
    }
    Confirm-That ($done.ExitCode -eq 0) 'its own check finds no problem'
    Confirm-That ([bool](Select-String -Path $report -Pattern '^OK   Program files' -Quiet)) 'all its parts are there'
}

Write-Host '== The installed programs with sample data'
$env:JOBHELPER_PROGRAM = $app
$env:JOBHELPER_WORKER = $worker
uv run --no-sync pytest tests/e2e/test_accessibility.py tests/e2e/test_two_laptops.py tests/e2e/test_worker_window.py
Confirm-That ($LASTEXITCODE -eq 0) 'the tests with the installed programs pass'

Write-Host '== The real window'
Start-Process 'jobhelper://job/1'
Wait-For { (Get-Process JobHelper -ErrorAction SilentlyContinue).MainWindowTitle -match 'Job Helper' } 'a link opens the window'
Wait-For { Test-Path (Join-Path $data 'running.json') } 'the app is ready'
Wait-For { Get-Process msedgewebview2 -ErrorAction SilentlyContinue } 'the window shows a page'
Start-Process $app
Start-Sleep -Seconds 5
Confirm-That (@(Get-Process JobHelper).Count -eq 1) 'a second start uses the same window'
$again = Start-Process (Get-ChildItem dist\installers\JobHelper-Setup-*.exe).FullName -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES' -Wait -PassThru
Confirm-That ($again.ExitCode -ne 0) 'an update does not start while the app is open'
$null = (Get-Process JobHelper).CloseMainWindow()
Wait-For { -not (Get-Process JobHelper -ErrorAction SilentlyContinue) } 'the app closes'
Confirm-That (Test-Path (Join-Path $data 'data\jobhelper.db')) 'its records are saved'

$wrong = Start-Process $app -ArgumentList '--engine', 'mock' -PassThru
Wait-For { $wrong.Refresh(); $wrong.MainWindowTitle -eq 'Job Helper' } 'a problem at the start is shown in a box'
$null = $wrong.CloseMainWindow()
Wait-For { $wrong.HasExited } 'the box closes'

Start-Process $worker
Wait-For { (Get-Process JobHelperWorker -ErrorAction SilentlyContinue).MainWindowTitle -match 'Job Helper Worker' } 'the worker opens'
Stop-Process -Name JobHelperWorker
Wait-For { -not (Get-Process JobHelperWorker -ErrorAction SilentlyContinue) } 'the worker is closed'

Write-Host '== Update and remove'
$again = Start-Process (Get-ChildItem dist\installers\JobHelper-Setup-*.exe).FullName -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES' -Wait -PassThru
Confirm-That ($again.ExitCode -eq 0) 'installing it again works'
New-ItemProperty $start -Name JobHelperWorker -Value 'x' -Force | Out-Null
foreach ($one in $both) {
    $folder = Join-Path $programs $one.Title
    Start-Process "$folder\unins000.exe" -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES' -Wait
    Wait-For { -not (Test-Path "$folder\$($one.Program).exe") } "$($one.Title) is removed"
    Confirm-That (-not (Test-Path (Join-Path $menu "$($one.Title).lnk"))) 'it is not in the Start menu any more'
}
Confirm-That (-not (Test-Path $link)) 'its links are removed'
Confirm-That (-not (Get-ItemProperty $start).PSObject.Properties['JobHelperWorker']) 'it does not start with Windows any more'
Confirm-That (Test-Path (Join-Path $data 'data\jobhelper.db')) "Dad's records are still there"

Write-Host '== Everything on one laptop'
Remove-Item "$env:LOCALAPPDATA\JobHelperWorker" -Recurse -Force -ErrorAction SilentlyContinue
$setup = (Get-ChildItem dist\installers\JobHelper-OneLaptop-Setup-*.exe).FullName
$quiet = '/VERYSILENT', '/SUPPRESSMSGBOXES'
$done = Start-Process $setup -ArgumentList $quiet -Wait -PassThru
Confirm-That ($done.ExitCode -eq 0) 'one installer installs both programs'
$worker = Join-Path $programs 'Job Helper\worker\JobHelperWorker.exe'
Confirm-That (Test-Path $worker) 'the worker is beside the app'
Confirm-That (Test-Path (Join-Path $menu 'Job Helper Worker.lnk')) 'the Helper finds it in the Start menu'

$env:JOBHELPER_WORKER = $worker
uv run --no-sync pytest tests/e2e/test_one_laptop.py tests/e2e/test_worker_window.py
Confirm-That ($LASTEXITCODE -eq 0) 'the tests with both programs pass'

Start-Process $app
Wait-For { (Get-Process JobHelper -ErrorAction SilentlyContinue).MainWindowTitle -match 'Job Helper' } 'the app opens'
Wait-For { Test-Path (Join-Path $data 'exchange\worker\heartbeat.json') } 'searching is there by itself'
Confirm-That (-not (Get-Process JobHelperWorker).MainWindowTitle) 'the worker shows no window'
$settings = Get-Content "$env:LOCALAPPDATA\JobHelperWorker\config.toml" -Raw
Confirm-That ($settings -match 'name = "claude"') 'it uses the Claude account'
$null = (Get-Process JobHelper).CloseMainWindow()
Wait-For { -not (Get-Process JobHelper -ErrorAction SilentlyContinue) } 'the app closes'
Start-Sleep -Seconds 3
Confirm-That ([bool](Get-Process JobHelperWorker -ErrorAction SilentlyContinue)) 'a search would go on'
$done = Start-Process $setup -ArgumentList $quiet -Wait -PassThru
Confirm-That ($done.ExitCode -eq 0) 'an update stops the worker by itself'
Start-Process $worker -ArgumentList '--hidden'
Wait-For { Get-Process JobHelperWorker -ErrorAction SilentlyContinue } 'the worker is open'
Start-Process (Join-Path $programs 'Job Helper\unins000.exe') -ArgumentList $quiet -Wait
Wait-For { -not (Test-Path $worker) -and -not (Test-Path $app) } 'both programs are removed'
Confirm-That (-not (Get-Process JobHelperWorker -ErrorAction SilentlyContinue)) 'nothing is left running'
Confirm-That (-not (Test-Path (Join-Path $menu 'Job Helper Worker.lnk'))) 'the Start menu is clean'
Confirm-That (Test-Path (Join-Path $data 'data\jobhelper.db')) "Dad's records are still there"

# Every version that was given to Dad, with the checksum of its installer. Add new ones, and keep the old.
$published = [ordered]@{
    '0.10.0' = 'ce50e47c327997f2d25b9bd2f32f7853f9196ba243faac223cbb033196324b69'
    '0.11.0' = 'b1b2738a2a480d4fec4d851e094eb6666feabc4b7b9fb2e507e00fb47a182f2e'
}
foreach ($old in $published.Keys) {
    Write-Host "== From the published version $old to this one, with the button in the app"
    $oldSetup = Join-Path $env:TEMP 'Install-Job-Helper-old.exe'
    Invoke-WebRequest -UseBasicParsing "https://github.com/ken2k7/JobHunter/releases/download/v$old/Install-Job-Helper.exe" -OutFile $oldSetup
    Confirm-That ((Get-FileHash $oldSetup -Algorithm SHA256).Hash -eq $published[$old]) 'the published installer is the right one'
    $workerData = Join-Path $env:LOCALAPPDATA 'JobHelperWorker'
    Remove-Item $data, $workerData, $documents -Recurse -Force -ErrorAction SilentlyContinue
    $done = Start-Process $oldSetup -ArgumentList $quiet -Wait -PassThru
    Confirm-That ($done.ExitCode -eq 0) 'the old version is installed'
    Confirm-That ((Get-Item $app).VersionInfo.ProductVersion -eq $old) 'it is the old version'

    # Everything that Dad can have by then: records, files that he edited, and settings of both programs.
    $records = Join-Path $data 'data\jobhelper.db'
    uv run --no-sync python -m tests.old_data fill $old $records $documents
    Confirm-That ($LASTEXITCODE -eq 0) 'there are jobs, notes, chats and files'
    New-Item -ItemType Directory -Force $workerData | Out-Null
    Set-Content (Join-Path $data 'config.toml') "[gemini]`nstop_qar = 12"
    Set-Content (Join-Path $workerData 'config.toml') 'automatic = false'
    Start-Process $app
    Wait-For { (Get-Process JobHelper -ErrorAction SilentlyContinue).MainWindowTitle -match 'Job Helper' } 'the old version opens'
    $beat = Join-Path $data 'exchange\worker\heartbeat.json'
    Wait-For { Test-Path $beat } 'its worker is there'

    # The same options as in src/jobhelper/app/services/updates.py.
    $new = Join-Path (Get-Location) 'dist\installers\release\Install-Job-Helper.exe'
    $sums = Get-Content 'dist\installers\release\SHA256SUMS.txt'
    Confirm-That ($sums -eq "$((Get-FileHash $new -Algorithm SHA256).Hash.ToLower())  Install-Job-Helper.exe") 'its checksum is beside it'
    $update = Start-Process $new -ArgumentList '/SILENT', '/NORESTART', '/OPENAGAIN=1' -PassThru
    $null = $update.Handle  # Without this, Windows forgets the exit code.
    $oldId = (Get-Process JobHelper).Id
    Start-Sleep -Seconds 5
    Confirm-That (-not $update.HasExited -and [bool](Get-Process -Id $oldId -ErrorAction SilentlyContinue)) 'the installer waits until the app has closed'
    Remove-Item $beat
    $null = (Get-Process -Id $oldId).CloseMainWindow()
    Wait-For { $update.HasExited } 'the new version is installed without a question' 300
    Confirm-That ($update.ExitCode -eq 0) 'without a problem'
    Wait-For { (Get-Process JobHelper -ErrorAction SilentlyContinue).MainWindowTitle -match 'Job Helper' } 'the app opens again by itself'
    Confirm-That ((Get-Process JobHelper).Id -ne $oldId) 'it is a new start'
    $version = uv run --no-sync python -c 'import jobhelper; print(jobhelper.__version__)'
    Confirm-That ((Get-Item $app).VersionInfo.ProductVersion -eq $version) 'it is the new version'
    Wait-For { Test-Path $beat } 'searching goes on by itself'
    $null = (Get-Process JobHelper).CloseMainWindow()
    Wait-For { -not (Get-Process JobHelper -ErrorAction SilentlyContinue) } 'the app closes'
    uv run --no-sync python -m tests.old_data check $old $records $documents
    Confirm-That ($LASTEXITCODE -eq 0) 'every record and every file is as it was'
    Confirm-That ((Get-Content (Join-Path $data 'config.toml') -Raw) -match 'stop_qar = 12') 'the settings of the app are as they were'
    Confirm-That ((Get-Content (Join-Path $workerData 'config.toml') -Raw) -match 'automatic = false') 'the settings of the worker, too'
    Start-Process (Join-Path $programs 'Job Helper\unins000.exe') -ArgumentList $quiet -Wait
    Wait-For { -not (Test-Path $worker) -and -not (Test-Path $app) } 'it can be removed as before'
    Confirm-That (Test-Path $records) "Dad's records are still there"
}
