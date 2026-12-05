<# : batch portion
@echo off
setlocal
set "SETUP_SELF=%~f0"
if /i "%~1"=="elevated" goto run
fltmc >nul 2>&1 && goto run
echo Requesting administrator rights...
powershell.exe -NoProfile -Command "Start-Process -FilePath $env:SETUP_SELF -ArgumentList 'elevated' -Verb RunAs"
if errorlevel 1 pause
exit /b
:run
powershell.exe -NoProfile -Command "Invoke-Expression (Get-Content -Raw -LiteralPath $env:SETUP_SELF)"
echo.
echo Exit code: %ERRORLEVEL%
pause
exit /b
#>

# One-file PC setup: downloads each installer, checks its code signature, then
# installs them one after another. Needs only what ships with Windows
# (cmd.exe and Windows PowerShell 5.1). Double-click this file.
#
# The lines above the "#>" marker are the batch part: it asks for administrator
# rights once, then hands this same file to PowerShell. Everything below is PowerShell.
# This file is ASCII-only on purpose: PowerShell 5.1 reads it as the system code page.

$ErrorActionPreference = 'Stop'

# Refuse to run a downloaded file unless Windows reports its signature as valid AND
# the signing certificate names the expected publisher. Set to $false only if a
# vendor changes its certificate and you have checked the new one yourself.
$RequireValidSignature = $true

# A program that already has an entry in Windows' installed-programs list is not
# downloaded or installed again. Set to $false to force a reinstall of everything.
$SkipInstalled = $true

# An installer still running after this long is reported as failed and left running;
# the script moves on to the next one instead of waiting forever.
$InstallTimeoutMinutes = 10

# Programs to open when the installs are done. Each entry is matched against the names
# of Start Menu and desktop shortcuts, so no install path is assumed. Whether these
# installers create a shortcut in silent mode is NOT confirmed; the log says if none is found.
$LaunchAfterInstall = @('FixPing', 'Nexon Launcher')

# Windows account: the signed-in local account is renamed to this name and its password
# is set to what you type when the script starts. The password is asked for instead of
# being stored here because this file is public. '' skips the account step entirely.
# A rename changes the sign-in name only; the profile folder under C:\Users keeps its name.
$WindowsAccountName = 'hyoeng'

# Windows "Country or region" setting for the signed-in user. 244 is United States in
# Windows' location table; the script reads the setting back and logs the country name,
# so a wrong number shows up in the log. $null skips this step. Display language,
# regional format and time zone are not changed.
$WindowsGeoId = 244

# Order here is the install order. Edit Url to change a download source.
#
# Url         where the installer is downloaded from. '' means unset: the file must
#             then already be in the "installers" folder or next to this script.
# UrlSource   where the URL points. Files in the repository are the exact ones uploaded
#             on 2026-12-05, so those are pinned versions, not the vendors' latest.
# Signer      text that must appear in the signing certificate subject. Read from the
#             certificates inside the installer files uploaded on 2026-12-05.
# SilentArgs  switch for an install without windows. Jump Desktop Connect's is from
#             the vendor's documentation; the rest are the standard switch of the
#             installer framework found in each file and are NOT confirmed on these builds.
# Installed   pattern matched against the name in Windows' installed-programs list.
#             Taken from the list printed on a PC after this script's first run.
# LogArg      optional switch that makes the installer write its own log into the
#             "installers" folder. Standard for this installer type, NOT confirmed here.
# PerUser     installs into the signed-in user's profile instead of the whole machine.
$Packages = @(
    @{ Name = 'Visual C++ 2013 Redistributable x64'
       File = 'vcredist_2013_x64.exe'
       Installed = 'Microsoft Visual C++ 2013 Redistributable (x64)*'
       LogArg = '/log "{0}"'
       Url = 'https://raw.githubusercontent.com/imadanadaddy-wq/CW/main/installers/vcredist_2013_x64.exe'
       UrlSource = 'own GitHub repository, installers folder: the file uploaded on 2026-12-05'
       Signer = 'Microsoft Corporation'
       SilentArgs = '/install /quiet /norestart'
       OkCodes = @(0, 3010, 1641, 1638); PerUser = $false },

    @{ Name = 'Visual C++ v14 Redistributable x64'
       File = 'VC_redist.x64.exe'
       Installed = 'Microsoft Visual C++ v14 Redistributable (x64)*'
       LogArg = '/log "{0}"'
       Url = 'https://raw.githubusercontent.com/imadanadaddy-wq/CW/main/installers/VC_redist.x64.exe'
       UrlSource = 'own GitHub repository, installers folder: the file uploaded on 2026-12-05'
       Signer = 'Microsoft Corporation'
       SilentArgs = '/install /quiet /norestart'
       OkCodes = @(0, 3010, 1641, 1638); PerUser = $false },

    @{ Name = 'Nexon Launcher'
       File = 'NexonLauncherSetup.exe'
       Installed = 'Nexon Launcher'
       Url = 'https://raw.githubusercontent.com/imadanadaddy-wq/CW/main/installers/NexonLauncherSetup.exe'
       UrlSource = 'own GitHub repository, installers folder: the file uploaded on 2026-12-05'
       Signer = 'NEXON Korea Corporation'
       SilentArgs = '/S'
       OkCodes = @(0); PerUser = $false },

    @{ Name = 'Jump Desktop Connect'
       File = 'JumpDesktopConnect.exe'
       Installed = 'Jump Desktop Connect'
       Url = 'https://raw.githubusercontent.com/imadanadaddy-wq/CW/main/installers/JumpDesktopConnect.exe'
       UrlSource = 'own GitHub repository, installers folder: the file uploaded on 2026-12-05'
       Signer = 'PHASEFIVE SYSTEMS'
       SilentArgs = '/qn'
       OkCodes = @(0, 3010, 1641); PerUser = $false },

    @{ Name = 'FixPing'
       File = 'FixPingSetup.exe'
       Installed = 'FixPing*'
       Url = 'https://raw.githubusercontent.com/imadanadaddy-wq/CW/main/installers/FixPingSetup.exe'
       UrlSource = 'own GitHub repository, installers folder: the file uploaded on 2026-12-05'
       Signer = 'Kinasov Anton Vladimirovich'
       SilentArgs = '/S'
       OkCodes = @(0); PerUser = $false },

    @{ Name = 'Discord'
       File = 'DiscordSetup.exe'
       Installed = 'Discord'
       Url = 'https://discord.com/api/downloads/distributions/app/installers/latest?channel=stable&platform=win&arch=x64'
       UrlSource = 'discord.com download endpoint as quoted on third-party pages; latest version. The file is over the 100 MB GitHub limit so it is not in the repository'
       Signer = 'Discord Inc.'
       SilentArgs = '-s'
       OkCodes = @(0); PerUser = $true }
)

$Root = Split-Path -Parent $env:SETUP_SELF
$DownloadDir = Join-Path $Root 'installers'
$LogPath = Join-Path $Root 'setup-log.txt'

function Write-Log([string]$Message) {
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Host $line
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

# Returns $null when the file is acceptable, otherwise the reason it is not.
function Test-Installer([string]$Path, [string]$ExpectedSigner) {
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        $header = New-Object byte[] 2
        $read = $stream.Read($header, 0, 2)
    } finally {
        $stream.Dispose()
    }
    if ($read -ne 2 -or $header[0] -ne 0x4D -or $header[1] -ne 0x5A) {
        return 'not a Windows executable (the server probably returned a web page)'
    }
    if (-not $RequireValidSignature) { return $null }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid') { return "signature status is $($signature.Status)" }
    $subject = $signature.SignerCertificate.Subject
    if ($subject.IndexOf($ExpectedSigner, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) {
        return "signed by an unexpected publisher: $subject"
    }
    return $null
}

# Returns the installed version text, or $null when no matching program is listed.
function Get-InstalledVersion([string]$NamePattern) {
    $listKeys = @(
        'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
    )
    $entry = Get-ItemProperty -Path $listKeys -ErrorAction SilentlyContinue |
        Where-Object { $_.DisplayName -like $NamePattern } |
        Select-Object -First 1
    if ($null -eq $entry) { return $null }
    if ($entry.DisplayVersion) { return [string]$entry.DisplayVersion }
    return 'unknown version'
}

function Get-Installer($Package) {
    foreach ($folder in @($DownloadDir, $Root)) {
        $existing = Join-Path $folder $Package.File
        if (Test-Path -LiteralPath $existing -PathType Leaf) {
            $problem = Test-Installer $existing $Package.Signer
            if ($null -eq $problem) {
                Write-Log ("FOUND  {0}  using existing file {1}" -f $Package.Name, $existing)
                return $existing
            }
            Write-Log ("IGNORED  existing file {0}: {1}" -f $existing, $problem)
        }
    }
    if ([string]::IsNullOrWhiteSpace($Package.Url)) {
        throw "no download URL is set and $($Package.File) was not found in $DownloadDir"
    }

    $target = Join-Path $DownloadDir $Package.File
    $partial = "$target.part"
    Write-Log ("DOWNLOAD  {0}  from {1}" -f $Package.Name, $Package.Url)
    $client = New-Object System.Net.WebClient
    try {
        $client.Headers['User-Agent'] = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
        $client.DownloadFile($Package.Url, $partial)
    } finally {
        $client.Dispose()
    }
    $problem = Test-Installer $partial $Package.Signer
    if ($null -ne $problem) {
        Remove-Item -LiteralPath $partial -Force
        throw "downloaded file rejected: $problem"
    }
    Move-Item -LiteralPath $partial -Destination $target -Force
    return $target
}

# Windows PowerShell 5.1 does not offer TLS 1.2 by default on older Windows 10 builds.
[System.Net.ServicePointManager]::SecurityProtocol =
    [System.Net.ServicePointManager]::SecurityProtocol -bor [System.Net.SecurityProtocolType]::Tls12

New-Item -ItemType Directory -Path $DownloadDir -Force | Out-Null
Write-Log '=== Setup started ==='

# A per-user installer run from an administrator prompt that belongs to a different
# account would install into that other account's profile. Accounts are compared by
# security identifier, never by name: after a rename Windows cannot resolve names for
# the session that is still signed in (error 0x80070534) until the PC restarts.
$currentSidObject = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$currentSid = $currentSidObject.Value
$differentAccount = $false
try {
    $shellOwners = @(Get-CimInstance -ClassName Win32_Process -Filter "Name='explorer.exe'" |
        ForEach-Object { (Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid).Sid } |
        Where-Object { $_ })
    if ($shellOwners.Count -eq 0) {
        Write-Log 'NOTE  no desktop shell found; assuming the signed-in user is the account running this script.'
    } elseif ($shellOwners -notcontains $currentSid) {
        $differentAccount = $true
        Write-Log 'NOTE  this script runs under a different account than the signed-in user.'
    }
} catch {
    Write-Log ("NOTE  could not identify the signed-in user ({0}); assuming it is the account running this script." -f $_.Exception.Message)
}

$windowsResults = @()
function Add-WindowsResult([string]$Name, [string]$Status, [string]$Detail) {
    Write-Log ("{0}  {1}  {2}" -f $Status, $Name, $Detail)
    $script:windowsResults += [pscustomobject]@{ Name = $Name; Status = $Status; Detail = $Detail }
}

# The password is asked for now, so nothing needs attention later, but the account is
# only changed at the very end of the script.
$accountToChange = $null
$newPassword = $null
if ($WindowsAccountName) {
    if ($differentAccount) {
        Add-WindowsResult 'Windows account' 'SKIPPED' 'script runs under a different account than the signed-in user'
    } else {
        try {
            $accountToChange = Get-LocalUser -SID $currentSidObject
            if ("$($accountToChange.PrincipalSource)" -ne 'Local') {
                throw "$($accountToChange.Name) is a $($accountToChange.PrincipalSource) account; only a local account can be changed here"
            }
            $newPassword = Read-Host -AsSecureString -Prompt "New Windows password for '$($accountToChange.Name)' (press Enter to keep the current one)"
        } catch {
            $accountToChange = $null
            Add-WindowsResult 'Windows account' 'FAILED' $_.Exception.Message
        }
    }
}

if ($null -ne $WindowsGeoId) {
    if ($differentAccount) {
        Add-WindowsResult 'Windows region' 'SKIPPED' 'per-user setting; script runs under a different account than the signed-in user'
    } else {
        try {
            Set-WinHomeLocation -GeoId $WindowsGeoId
            $location = Get-WinHomeLocation
            if ($location.GeoId -ne $WindowsGeoId) { throw "setting reads back as $($location.GeoId)" }
            Add-WindowsResult 'Windows region' 'OK' "country or region is now $($location.HomeLocation)"
        } catch {
            Add-WindowsResult 'Windows region' 'FAILED' $_.Exception.Message
        }
    }
}

$results = @()
$rebootNeeded = $false

# Phase 1: fetch and verify everything, so a slow download never sits between two installs.
$ready = @{}
foreach ($package in $Packages) {
    if ($SkipInstalled) {
        $installedVersion = Get-InstalledVersion $package.Installed
        if ($null -ne $installedVersion) {
            $detail = "already installed ($installedVersion), not reinstalled"
            Write-Log ("OK  {0}  {1}" -f $package.Name, $detail)
            $results += [pscustomobject]@{ Name = $package.Name; Status = 'OK'; Detail = $detail }
            continue
        }
    }
    try {
        $ready[$package.Name] = Get-Installer $package
    } catch {
        Write-Log ("FAILED  {0}  download: {1}" -f $package.Name, $_.Exception.Message)
        $results += [pscustomobject]@{ Name = $package.Name; Status = 'FAILED'; Detail = "download: $($_.Exception.Message)" }
    }
}

# Phase 2: install in order, waiting for each installer to exit.
foreach ($package in $Packages) {
    if (-not $ready.ContainsKey($package.Name)) { continue }
    $path = $ready[$package.Name]

    if ($package.PerUser -and $differentAccount) {
        $detail = "per-user installer; run $path yourself as the signed-in user"
        Write-Log ("SKIPPED  {0}  {1}" -f $package.Name, $detail)
        $results += [pscustomobject]@{ Name = $package.Name; Status = 'SKIPPED'; Detail = $detail }
        continue
    }

    $status = 'FAILED'
    $arguments = $package.SilentArgs
    if ($package.LogArg) {
        $arguments = $arguments + ' ' + ($package.LogArg -f (Join-Path $DownloadDir ($package.File + '.log')))
    }
    Write-Log ("INSTALL  {0}  {1} {2}" -f $package.Name, $package.File, $arguments)
    try {
        $startArgs = @{ FilePath = $path; WorkingDirectory = $DownloadDir; PassThru = $true }
        if ($arguments) { $startArgs.ArgumentList = $arguments }
        $process = Start-Process @startArgs
        # Reading Handle makes ExitCode available after exit. WaitForExit waits for this
        # process only; Start-Process -Wait would also wait for programs the installer
        # launches at the end (Discord starts itself) and would never return.
        $null = $process.Handle
        if (-not $process.WaitForExit($InstallTimeoutMinutes * 60000)) {
            throw "still running after $InstallTimeoutMinutes minutes; left running, the script moved on"
        }
        $code = $process.ExitCode
        $detail = "exit code $code"
        if ($package.OkCodes -contains $code) {
            $status = 'OK'
            if ($code -eq 3010 -or $code -eq 1641) { $rebootNeeded = $true }
            if ($code -eq 1638) { $detail += ' (same or newer version already installed)' }
        }
    } catch {
        $detail = $_.Exception.Message
    }
    Write-Log ("{0}  {1}  {2}" -f $status, $package.Name, $detail)
    $results += [pscustomobject]@{ Name = $package.Name; Status = $status; Detail = $detail }
}

# Open the listed programs. Each shortcut is resolved to the program it points at and
# that program is started directly, then checked: handing the shortcut to explorer.exe
# reported success on a real PC without any window appearing. Started this way the
# programs run with this script's administrator rights.
$shortcutFolders = @(
    [Environment]::GetFolderPath('CommonPrograms'),
    [Environment]::GetFolderPath('Programs'),
    [Environment]::GetFolderPath('CommonDesktopDirectory'),
    [Environment]::GetFolderPath('DesktopDirectory')
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
$shortcutReader = New-Object -ComObject WScript.Shell
foreach ($name in $LaunchAfterInstall) {
    $shortcut = Get-ChildItem -LiteralPath $shortcutFolders -Filter '*.lnk' -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.BaseName -like "*$name*" -and $_.BaseName -notlike '*uninstall*' } |
        Select-Object -First 1
    if ($null -eq $shortcut) {
        Write-Log ("LAUNCH  {0}  no shortcut found, open it from the Start Menu" -f $name)
        continue
    }
    try {
        $link = $shortcutReader.CreateShortcut($shortcut.FullName)
        $target = $link.TargetPath
        if ($target -and (Test-Path -LiteralPath $target -PathType Leaf)) {
            $launchArgs = @{ FilePath = $target }
            if ($link.Arguments) { $launchArgs.ArgumentList = $link.Arguments }
            if ($link.WorkingDirectory -and (Test-Path -LiteralPath $link.WorkingDirectory)) {
                $launchArgs.WorkingDirectory = $link.WorkingDirectory
            }
            Start-Process @launchArgs
            Start-Sleep -Seconds 5
            $processName = [System.IO.Path]::GetFileNameWithoutExtension($target)
            $running = @(Get-Process -Name $processName -ErrorAction SilentlyContinue).Count
            if ($running -gt 0) {
                Write-Log ("LAUNCH  {0}  started {1}, {2} process(es) named {3} running" -f $name, $target, $running, $processName)
            } else {
                Write-Log ("LAUNCH  {0}  started {1} but no process named {2} is running 5 seconds later" -f $name, $target, $processName)
            }
        } else {
            Start-Process -FilePath $shortcut.FullName
            Write-Log ("LAUNCH  {0}  shortcut has no direct target, opened {1} (not checked)" -f $name, $shortcut.FullName)
        }
    } catch {
        Write-Log ("LAUNCH  {0}  failed: {1}" -f $name, $_.Exception.Message)
    }
}

# The account change is last on purpose. When it ran before the installs, the two
# installers that followed misbehaved (exit code 1603, then one that never exited).
if ($null -ne $accountToChange) {
    try {
        $changes = @()
        if ($newPassword.Length -gt 0) {
            Set-LocalUser -SID $currentSidObject -Password $newPassword
            $changes += 'password set'
        } else {
            $changes += 'password unchanged'
        }
        if ($accountToChange.Name -ne $WindowsAccountName) {
            Rename-LocalUser -SID $currentSidObject -NewName $WindowsAccountName
            $changes += "sign-in name changed from $($accountToChange.Name) to $WindowsAccountName; restart the PC before doing anything else"
        } else {
            $changes += 'sign-in name already correct'
        }
        Add-WindowsResult 'Windows account' 'OK' ($changes -join '; ')
    } catch {
        Add-WindowsResult 'Windows account' 'FAILED' $_.Exception.Message
    }
}

Write-Log '--- Summary ---'
foreach ($package in $Packages) {
    $result = $results | Where-Object { $_.Name -eq $package.Name } | Select-Object -First 1
    Write-Log ("{0,-8} {1}  {2}" -f $result.Status, $result.Name, $result.Detail)
}
foreach ($result in $windowsResults) {
    Write-Log ("{0,-8} {1}  {2}" -f $result.Status, $result.Name, $result.Detail)
}
if ($rebootNeeded) { Write-Log 'An installer reported that a restart is required.' }
Write-Log ("Log file: {0}" -f $LogPath)

if (@(@($results) + @($windowsResults) | Where-Object { $_.Status -ne 'OK' }).Count -gt 0) { exit 1 }
exit 0
