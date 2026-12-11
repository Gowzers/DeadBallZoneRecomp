<#
Dead Ball Zone Recompiled - one-click Windows builder.

Started by Build.bat. Sets up a private MSYS2 (pinned to the versions we tested, see
builder\msys2-lock.json), asks for your .cue, copies the disc into disc\, runs
tools\build_local.py and puts a shortcut on your desktop. No admin rights; nothing
is installed system-wide. Details: docs\builder.md.

Options (all optional; Build.bat passes them through):
  -Disc <file.cue>   use this disc instead of asking with a file dialog
  -InPlace           read the disc where it is instead of copying it into disc\
  -Action <name>     rebuild | disc | repair (default: ask when a build exists)
  -ImportFrom <dir>  copy memory cards and settings from an older install
  -SharedDir <dir>   where MSYS2 and the builder state live (default
                     %LOCALAPPDATA%\DeadBallZoneRecomp; or env DBZ_BUILDER_SHAREDDIR)
  -Yes               ask nothing (for scripted use); fail instead of asking
  -NoShortcut        don't create the desktop shortcut
  -NoStart           don't offer to start the game at the end
#>
[CmdletBinding()]
param(
    [string]$Disc = "",
    [switch]$InPlace,
    [ValidateSet("auto", "rebuild", "disc", "repair")][string]$Action = "auto",
    [string]$ImportFrom = "",
    [string]$SharedDir = "",
    [switch]$Yes,
    [switch]$NoShortcut,
    [switch]$NoStart
)

Set-StrictMode -Version 2
$ErrorActionPreference = "Stop"
$ProgressPreference = "Continue"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
Add-Type -AssemblyName System.Windows.Forms

$Root = Split-Path -Parent $PSScriptRoot
$Version = (Get-Content -Raw (Join-Path $Root "VERSION")).Trim()
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "builder-$Stamp.txt"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$BuildLogRel = "logs/build-$Stamp.txt"
$Started = Get-Date
$StepNo = 0
$StepTotal = 5
$ShortcutName = "Dead Ball Zone.lnk"
$ShortcutTag = "Dead Ball Zone Recompiled"

# ------------------------------------------------------------------ logging ----

function Hide-Personal([string]$s) {
    # Logs are meant to be attached to public issues: no user name, no PC name.
    if ($env:USERPROFILE) { $s = $s -ireplace [regex]::Escape($env:USERPROFILE), "%USERPROFILE%" }
    $up = ($env:USERPROFILE -replace "\\", "/")
    if ($up) { $s = $s -ireplace [regex]::Escape($up), "%USERPROFILE%" }
    if ($env:USERNAME) { $s = $s -ireplace ("(?<=[\\/])" + [regex]::Escape($env:USERNAME) + "(?=[\\/]|$)"), "<user>" }
    if ($env:COMPUTERNAME) { $s = $s -ireplace ("\b" + [regex]::Escape($env:COMPUTERNAME) + "\b"), "<pc>" }
    return $s
}

function Write-Log([string]$msg) {
    # An antivirus scan or an open viewer can hold the log for a moment: retry, and never
    # let the log stop the builder.
    $line = (Hide-Personal $msg) + "`r`n"
    for ($i = 0; $i -lt 20; $i++) {
        try { [System.IO.File]::AppendAllText($LogFile, $line, $script:Utf8NoBom); return }
        catch { Start-Sleep -Milliseconds 50 }
    }
}

function Say([string]$msg, [string]$color = "") {
    if ($color) { Write-Host $msg -ForegroundColor $color } else { Write-Host $msg }
    Write-Log $msg
}

function Start-Step([string]$title) {
    $script:StepNo++
    Say ""
    Say ("[{0}/{1}] {2}" -f $script:StepNo, $StepTotal, $title) "Cyan"
}

function Stop-Builder([string]$cause, [string]$detail = "") {
    Write-Progress -Activity "Dead Ball Zone" -Completed
    # Don't leave pacman or the build running behind us (pacman would block on its pipe).
    if ($script:Msys) { try { Stop-MsysProcesses } catch { } }
    Say ""
    $where = if ($script:StepNo -gt 0) { "step $($script:StepNo)" } else { "the checks before step 1" }
    Say ("ERROR in {0}: {1}" -f $where, $cause) "Red"
    if ($detail) { Say $detail "Red" }
    Say ("Log: {0}" -f $LogFile) "Yellow"
    Say "If you open an issue, attach this log (it contains no disc data and no user name)."
    if (-not $Yes) {
        $text = "Stopped in {0}:`n`n{1}`n`n{2}`n`nLog file:`n{3}" -f $where, $cause, $detail, $LogFile
        [System.Windows.Forms.MessageBox]::Show($text, "Dead Ball Zone builder",
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
    }
    exit 1
}

function Ask([string]$question, [bool]$default = $true) {
    if ($Yes) { return $default }
    $hint = "[Y/n]"
    if (-not $default) { $hint = "[y/N]" }
    $a = Read-Host "$question $hint"
    Write-Log "$question $hint -> $a"
    if ($a -eq "") { return $default }
    return ($a -match "^[yYjJoO]")
}

function Format-GB([double]$bytes) { return "{0:N1} GB" -f ($bytes / 1GB) }

# ----------------------------------------------------------- small helpers ----

function Test-CleanPath([string]$p, [int]$max) {
    # MSYS2 and our build need ASCII paths without spaces; MAX_PATH needs a short root.
    if ($p.Length -gt $max) { return "it is longer than $max characters" }
    if ($p -notmatch "^[\x21-\x7E]+$") {
        if ($p -match " ") { return "it contains a space" }
        return "it contains non-ASCII characters"
    }
    return ""
}

function Get-FreeBytes([string]$path) {
    $q = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($path))
    return (New-Object System.IO.DriveInfo($q)).AvailableFreeSpace
}

function Get-DriveKey([string]$path) {
    return ([System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($path))).ToUpperInvariant()
}

function Read-Json([string]$path) {
    return (Get-Content -Raw -Encoding UTF8 $path | ConvertFrom-Json)
}

function Get-Sha256([string]$path) {
    return (Get-FileHash -Algorithm SHA256 -Path $path).Hash.ToLowerInvariant()
}

function Save-Download([string[]]$urls, [string]$dest, [long]$size, [string]$sha) {
    # Download to dest (kept if it already verifies), trying each URL; check size + SHA-256.
    if ((Test-Path $dest) -and ((Get-Item $dest).Length -eq $size) -and ((Get-Sha256 $dest) -eq $sha)) { return }
    $part = "$dest.part"
    $curl = Join-Path $env:SystemRoot "System32\curl.exe"
    foreach ($u in $urls) {
        Remove-Item -Force -ErrorAction SilentlyContinue $part
        Write-Log "download $u"
        try {
            if (Test-Path $curl) {
                & $curl -L --fail --silent --show-error --retry 3 --connect-timeout 30 --speed-limit 1024 --speed-time 60 -o $part $u 2>&1 | ForEach-Object { Write-Log "$_" }
                if ($LASTEXITCODE -ne 0) { continue }
            } else {
                [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                $old = $ProgressPreference; $ProgressPreference = "SilentlyContinue"
                Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $part
                $ProgressPreference = $old
            }
        } catch { Write-Log "download failed: $_"; continue }
        if ((Get-Item $part).Length -ne $size) { Write-Log "size mismatch"; continue }
        if ((Get-Sha256 $part) -ne $sha) { Write-Log "SHA-256 mismatch"; continue }
        Move-Item -Force $part $dest
        return
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $part
    $name = Split-Path -Leaf $dest
    Stop-Builder "Could not download $name." ("Check your internet connection and run Build.bat again. " +
        "If it keeps failing, the pinned file may have been removed from the MSYS2 mirrors: " +
        "download the newest builder release.")
}

# --------------------------------------------------------------- MSYS2 calls ----

$Scrub = @("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "CC", "CXX", "CFLAGS", "CXXFLAGS",
    "CPPFLAGS", "LDFLAGS", "CMAKE_GENERATOR", "CMAKE_PREFIX_PATH", "CMAKE_TOOLCHAIN_FILE",
    "PKG_CONFIG_PATH", "MSYSTEM", "MSYS2_PATH_TYPE", "CHERE_INVOKING")

function Invoke-Msys([string]$command, [string]$msystem = "MINGW64", [scriptblock]$onLine = $null) {
    # Run a bash command in our MSYS2 with a clean environment; returns the exit code.
    # Every output line goes to the log; onLine (if given) decides what reaches the screen.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $script:Msys "usr\bin\bash.exe"
    $psi.Arguments = '-lc "' + ($command -replace '"', '\"') + ' 2>&1"'
    $psi.WorkingDirectory = $Root
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    foreach ($v in $Scrub) { if ($psi.EnvironmentVariables.ContainsKey($v)) { $psi.EnvironmentVariables.Remove($v) } }
    $psi.EnvironmentVariables["MSYSTEM"] = $msystem
    $psi.EnvironmentVariables["CHERE_INVOKING"] = "1"
    $psi.EnvironmentVariables["MSYS2_PATH_TYPE"] = "minimal"
    Write-Log "`$ [$msystem] $command"
    $p = [System.Diagnostics.Process]::Start($psi)
    while ($null -ne ($line = $p.StandardOutput.ReadLine())) {
        Write-Log $line
        if ($onLine) { & $onLine $line }
    }
    $p.WaitForExit()
    Write-Log "-> exit $($p.ExitCode)"
    return $p.ExitCode
}

function Get-MsysOutput([string]$command, [string]$msystem = "MINGW64") {
    $script:captured = New-Object System.Collections.Generic.List[string]
    $rc = Invoke-Msys $command $msystem { param($l) $script:captured.Add($l) }
    return @{ rc = $rc; lines = $script:captured }
}

function Stop-MsysProcesses {
    # pacman may leave gpg-agent/dirmngr running; they lock files during a core update.
    Get-Process -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -and $_.Path.StartsWith($script:Msys, [StringComparison]::OrdinalIgnoreCase) } catch { $false }
    } | ForEach-Object { Write-Log "stopping $($_.ProcessName) ($($_.Id))"; Stop-Process -Force -Id $_.Id -ErrorAction SilentlyContinue }
}

# ----------------------------------------------------------------- state ----

function Get-State {
    if (Test-Path $script:StateFile) {
        try { return (Read-Json $script:StateFile) } catch { Write-Log "state file unreadable, starting fresh" }
    }
    return [pscustomobject]@{ schema = "dbz-builder-state-v1"; installs = @() }
}

function Get-Install($state) {
    foreach ($i in @($state.installs)) { if ($i.root -eq $Root) { return $i } }
    return $null
}

function Save-Install($state, [hashtable]$values) {
    $list = @(@($state.installs) | Where-Object { $_.root -ne $Root })
    $old = Get-Install $state
    $rec = [ordered]@{ root = $Root }
    if ($old) { foreach ($pr in $old.PSObject.Properties) { $rec[$pr.Name] = $pr.Value } }
    foreach ($k in $values.Keys) { $rec[$k] = $values[$k] }
    $state.installs = @($list + [pscustomobject]$rec)
    $state | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 $script:StateFile
}

# Anything unexpected still ends with a log entry and a message box.
trap { Stop-Builder "Unexpected error." (($_ | Out-String).Trim()) }

# ============================================================ 0. preflight ====

Write-Log "Dead Ball Zone Recompiled builder $Version, started $Started"
Write-Log ("Windows {0}, PowerShell {1}, 64-bit OS {2}" -f [Environment]::OSVersion.Version,
    $PSVersionTable.PSVersion, [Environment]::Is64BitOperatingSystem)
Write-Log "game folder: $Root"
Write-Host ""
Write-Host "Dead Ball Zone Recompiled $Version - builder" -ForegroundColor Green
Write-Host "Builds the game from your own disc. Log: $LogFile"

if (-not [Environment]::Is64BitOperatingSystem -or [Environment]::OSVersion.Version.Major -lt 10) {
    Stop-Builder "This needs 64-bit Windows 10 or 11."
}

$why = Test-CleanPath $Root 80
$bad = ""
if ($why) { $bad = "The game folder's path doesn't work for the build: $why." }
elseif ($Root.StartsWith("\\")) { $bad = "The game folder is on a network share." }
elseif ((New-Object System.IO.DriveInfo((Get-DriveKey $Root))).DriveType -eq "Network") { $bad = "The game folder is on a network drive." }
elseif ($env:ProgramFiles -and $Root.StartsWith($env:ProgramFiles, [StringComparison]::OrdinalIgnoreCase)) { $bad = "The game folder is inside Program Files." }
else {
    foreach ($od in @($env:OneDrive, $env:OneDriveConsumer, $env:OneDriveCommercial)) {
        if ($od -and $Root.StartsWith($od, [StringComparison]::OrdinalIgnoreCase)) { $bad = "The game folder is inside OneDrive (it would upload ~1 GB of build files)." }
    }
}
if ($bad) {
    $target = "C:\DBZRecomp\DeadBallZoneRecomp-$Version"
    Say $bad "Yellow"
    if ((-not $Yes) -and (-not (Test-Path $target)) -and (Ask "Copy the game folder to $target and continue from there?")) {
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        Copy-Item -Recurse -Force -Path (Join-Path $Root "*") -Destination $target
        Say "Copied. Starting the builder in $target ..."
        $bat = Join-Path $target "Build.bat"
        Start-Process -FilePath $bat -WorkingDirectory $target
        exit 0
    }
    Stop-Builder $bad ("Move the extracted folder to a short path without spaces, for example " +
        "C:\Games\DeadBallZoneRecomp, and run Build.bat there.")
}

if ((-not $SharedDir) -and $env:DBZ_BUILDER_SHAREDDIR) { $SharedDir = $env:DBZ_BUILDER_SHAREDDIR }
if (-not $SharedDir) {
    $SharedDir = Join-Path $env:LOCALAPPDATA "DeadBallZoneRecomp"
    if (Test-CleanPath $SharedDir 60) { $SharedDir = "C:\DBZRecomp\shared" }
}
$why = Test-CleanPath $SharedDir 60
if ($why) { Stop-Builder "The MSYS2 folder $SharedDir doesn't work: $why." "Pass -SharedDir with a short ASCII path." }
New-Item -ItemType Directory -Force -Path $SharedDir | Out-Null
$Msys = Join-Path $SharedDir "msys64"
$StateFile = Join-Path $SharedDir "builder.json"
$Downloads = Join-Path $SharedDir "downloads"
$LockFile = Join-Path $PSScriptRoot "msys2-lock.json"
$Lock = Read-Json $LockFile
$LockSha = Get-Sha256 $LockFile
$Marker = Join-Path $Msys ".dbz-builder-complete"
$Owned = Join-Path $Msys ".dbz-builder-owned"
$State = Get-State
$Mine = Get-Install $State
Write-Log "shared folder: $SharedDir"

$MsysReady = (Test-Path $Marker) -and ((Get-Content -Raw $Marker).Trim() -eq $LockSha) -and (Test-Path (Join-Path $Msys "usr\bin\bash.exe"))
$Exe = Join-Path $Root "build-release\Dead_Ball_Zone.exe"
$HasBuild = Test-Path $Exe

$Mode = $Action
if ($Mode -eq "auto") {
    $Mode = "first"
    if ($HasBuild -and $Mine) {
        if ($Yes) { $Mode = "rebuild" }
        else {
            Write-Host ""
            Write-Host "This folder already has a build. What do you want to do?"
            Write-Host "  1  Rebuild (after an update or a change)        [default]"
            Write-Host "  2  Use a different disc"
            Write-Host "  3  Repair the toolchain (reinstall MSYS2 packages), then rebuild"
            Write-Host "  4  Quit"
            $c = Read-Host "Choice"
            Write-Log "menu -> $c"
            switch ($c) { "2" { $Mode = "disc" } "3" { $Mode = "repair" } "4" { exit 0 } default { $Mode = "rebuild" } }
        }
    }
}
if ($Mode -eq "repair") { $MsysReady = $false }

$pkgBytes = 0
foreach ($p in $Lock.packages) { $pkgBytes += [long]$p.size }
$dlBytes = $pkgBytes + [long]$Lock.base.size

# Space: MSYS2 ~1.9 GB installed + packages while installing; build tree ~1 GB; disc copy.
$need = @{}
function Add-Need([string]$path, [double]$bytes) {
    $k = Get-DriveKey $path
    if ($need.ContainsKey($k)) { $need[$k] += $bytes } else { $need[$k] = $bytes }
}
if (-not $MsysReady) { Add-Need $SharedDir (2.2GB + $dlBytes) }
if (-not $HasBuild) { Add-Need $Root 1.1GB }
$discBytes = 372935472
$m = [regex]::Match((Get-Content -Raw (Join-Path $Root "game.toml")), "known_sizes\s*=\s*\[\s*(\d+)")
if ($m.Success) { $discBytes = [long]$m.Groups[1].Value }
$DiscDir = Join-Path $Root "disc"

# The .bin files a .cue names (FILE lines), as written in the .cue.
function Get-CueFiles([string]$cue) {
    $out = @()
    foreach ($ln in (Get-Content $cue)) {
        $fm = [regex]::Match($ln, '^\s*FILE\s+(?:"([^"]+)"|(\S+))\s+\S+\s*$', "IgnoreCase")
        if ($fm.Success) { $v = $fm.Groups[1].Value; if (-not $v) { $v = $fm.Groups[2].Value }; $out += $v }
    }
    return ,$out
}
# A disc already in disc\ (put there by hand or by an earlier run): exactly one .cue whose
# one .bin is next to it with the supported size. Returns the .cue path or $null.
function Get-ReadyDisc {
    if (-not (Test-Path $DiscDir)) { return $null }
    $cues = @(Get-ChildItem -Path $DiscDir -Filter *.cue -File)
    if ($cues.Count -ne 1) { return $null }
    $f = Get-CueFiles $cues[0].FullName
    if ($f.Count -ne 1) { return $null }
    $bin = Join-Path $DiscDir $f[0]
    if ((Test-Path $bin) -and (Get-Item $bin).Length -eq $discBytes) { return $cues[0].FullName }
    return $null
}
$ReadyDisc = $null
if ((-not $Disc) -and (-not $InPlace) -and $Mode -ne "disc") { $ReadyDisc = Get-ReadyDisc }
if ((-not $InPlace) -and (-not $ReadyDisc) -and ($Mode -in @("first", "disc"))) { Add-Need $Root $discBytes }

if ($Mode -eq "first" -and -not $Yes) {
    Write-Host ""
    Write-Host "What happens now:"
    if (-not $MsysReady) {
        Write-Host ("  - download MSYS2 and the compiler packages we tested ({0}) into" -f (Format-GB $dlBytes))
        Write-Host "    $Msys"
        Write-Host "    (private to this game; no admin rights, nothing installed system-wide)"
    } else { Write-Host "  - reuse the MSYS2 in $Msys" }
    if ($ReadyDisc) { Write-Host "  - use the disc already in disc\: $(Split-Path -Leaf $ReadyDisc)" }
    elseif ($InPlace) { Write-Host "  - you pick your .cue; it is read where it is (-InPlace, no copy)" }
    else { Write-Host "  - you pick your .cue; it and its .bin are copied into disc\ in this folder" }
    Write-Host "  - translate and compile the game (a few minutes on a fast PC, up to ~30 min)"
    Write-Host "  - put a 'Dead Ball Zone' shortcut on your desktop"
    foreach ($k in $need.Keys) { Write-Host ("  - needs about {0} free on {1}" -f (Format-GB ($need[$k] + 0.5GB)), $k) }
    if (-not (Ask "Continue?")) { exit 0 }
}
foreach ($k in $need.Keys) {
    $free = Get-FreeBytes $k
    Write-Log ("space {0}: need {1}, free {2}" -f $k, $need[$k], $free)
    if ($free -lt ($need[$k] + 0.5GB)) {
        $hint = "Free some space on $k and run Build.bat again."
        if ((-not $InPlace) -and ($Mode -in @("first", "disc"))) { $hint += " Or run  Build.bat -InPlace  to read the disc where it is (saves 0.4 GB)." }
        Stop-Builder ("Not enough disk space on {0}: {1} needed, {2} free." -f $k, (Format-GB ($need[$k] + 0.5GB)), (Format-GB $free)) $hint
    }
}

# ================================================================ 1. MSYS2 ====

Start-Step "Compiler toolchain (MSYS2)"
if ($MsysReady) {
    Say "Already installed in $Msys."
} else {
    if ((Test-Path $Msys) -and -not (Test-Path $Owned)) {
        Stop-Builder "$Msys exists but was not created by this builder." "Rename or remove it, or pass -SharedDir with another folder."
    }
    New-Item -ItemType Directory -Force -Path $Downloads | Out-Null
    # Not complete until this install (or repair) finishes: an interrupted one is redone.
    Remove-Item -Force -ErrorAction SilentlyContinue $Marker
    if (-not (Test-Path (Join-Path $Msys "usr\bin\bash.exe"))) {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $Msys
        $sfx = Join-Path $Downloads $Lock.base.file
        Say ("Downloading the MSYS2 base ({0:N0} MB) ..." -f ($Lock.base.size / 1MB))
        Save-Download @($Lock.base.url) $sfx ([long]$Lock.base.size) $Lock.base.sha256
        Say "Unpacking ..."
        $out = & $sfx -y "-o$SharedDir" 2>&1
        $out | ForEach-Object { Write-Log "$_" }
        if (-not (Test-Path (Join-Path $Msys "usr\bin\bash.exe"))) { Stop-Builder "Unpacking MSYS2 failed." "An antivirus may have blocked it; see docs\builder.md." }
        Set-Content -Path $Owned -Value "created by the Dead Ball Zone Recompiled builder" -Encoding ASCII
        Say "First start of MSYS2 (sets up its package keys, about a minute) ..."
        if ((Invoke-Msys "true" "MSYS") -ne 0) { Stop-Builder "MSYS2's first start failed." }
        Stop-MsysProcesses
    }

    $cache = Join-Path $Msys "var\cache\pacman\pkg"
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    $n = 0
    $total = @($Lock.packages).Count
    Say ("Downloading {0} packages ({1}) ..." -f $total, (Format-GB $pkgBytes))
    foreach ($p in $Lock.packages) {
        $n++
        Write-Progress -Activity "Downloading MSYS2 packages" -Status ("{0}/{1}  {2}" -f $n, $total, $p.name) -PercentComplete ([int](100 * $n / $total))
        $urls = @($Lock.mirrors | ForEach-Object { $_ + $p.repo + "/" + $p.file })
        Save-Download $urls (Join-Path $cache $p.file) ([long]$p.size) $p.sha256
    }
    Write-Progress -Activity "Downloading MSYS2 packages" -Completed

    # An interrupted run (window closed during pacman) leaves pacman's lock behind and may
    # leave a half-unpacked package: nothing of MSYS2 runs now (stopped above or never
    # started this run), so the lock is stale; --overwrite lets the retry replace the
    # half-unpacked files (every file comes from the hash-checked packages of the lock).
    Stop-MsysProcesses
    $dbLock = Join-Path $Msys "var\lib\pacman\db.lck"
    $interrupted = Test-Path $dbLock
    if ($interrupted) { Write-Log "removing stale $dbLock"; Remove-Item -Force $dbLock }

    # Phase 1: the packages the base already has (core system, incl. msys2-runtime),
    # then stop every MSYS2 process; phase 2: everything else.
    $r = Get-MsysOutput "pacman -Qq" "MSYS"
    if ($r.rc -ne 0) { Stop-Builder "pacman doesn't run." }
    $have = @{}
    foreach ($l in $r.lines) { $have[$l.Trim()] = $true }
    $core = @($Lock.packages | Where-Object { $have.ContainsKey($_.name) } | ForEach-Object { $_.file })
    $all = @($Lock.packages | ForEach-Object { $_.file })
    # LF only: bash reads these with $(cat ...), a CR would become part of each name.
    [System.IO.File]::WriteAllText((Join-Path $cache "dbz-core.txt"), (($core -join "`n") + "`n"))
    [System.IO.File]::WriteAllText((Join-Path $cache "dbz-all.txt"), (($all -join "`n") + "`n"))
    $showPacman = { param($l) if ($l -match "^(:: |error|warning: (?!.*downgrading))") { Write-Host "  $l" } }
    # Repair, or a retry after an interrupted pacman, reinstalls every package (one may be
    # half unpacked at the same version); otherwise packages at the locked version stay.
    $needed = if ($Mode -eq "repair" -or $interrupted) { "" } else { "--needed " }
    Say ("Installing the core system ({0} packages) ..." -f $core.Count)
    $rc = Invoke-Msys "cd /var/cache/pacman/pkg && pacman -U --noconfirm $needed--overwrite '*' `$(cat dbz-core.txt)" "MSYS" $showPacman
    Stop-MsysProcesses
    if ($rc -ne 0) { Stop-Builder "Installing the MSYS2 core packages failed." "Run Build.bat again and pick 'Repair the toolchain'." }
    Say ("Installing the compiler and tools ({0} packages in all) ..." -f $all.Count)
    $rc = Invoke-Msys "cd /var/cache/pacman/pkg && pacman -U --noconfirm $needed--overwrite '*' `$(cat dbz-all.txt)" "MSYS" $showPacman
    Stop-MsysProcesses
    if ($rc -ne 0) { Stop-Builder "Installing the MSYS2 packages failed." "Run Build.bat again and pick 'Repair the toolchain'." }

    # Every pinned package must be installed at exactly its pinned version.
    $r = Get-MsysOutput "pacman -Q" "MSYS"
    $inst = @{}
    foreach ($l in $r.lines) { $f = $l.Trim() -split " "; if ($f.Count -eq 2) { $inst[$f[0]] = $f[1] } }
    $wrong = @($Lock.packages | Where-Object { -not $inst.ContainsKey($_.name) -or $inst[$_.name] -ne $_.version } | ForEach-Object { "$($_.name) $($_.version)" })
    if ($wrong.Count) { Stop-Builder "MSYS2 doesn't match the tested versions." ("Not installed as pinned: " + ($wrong -join ", ")) }
    $extra = @($inst.Keys | Where-Object { $n2 = $_; -not (@($Lock.packages | Where-Object { $_.name -eq $n2 }).Count) })
    if ($extra.Count) { Write-Log ("extra packages from the base (fine): " + ($extra -join ", ")) }

    Get-ChildItem -Path $cache -File | Remove-Item -Force -ErrorAction SilentlyContinue
    Set-Content -Path $Marker -Value $LockSha -Encoding ASCII
    Say ("Installed: {0} packages, all at the tested versions." -f $all.Count) "Green"
}
$r = Get-MsysOutput "gcc --version | head -1; cmake --version | head -1; echo ninja `$(ninja --version); python -c 'import sys, numpy; print(sys.version.split()[0], numpy.__version__)'"
foreach ($l in $r.lines) { Say "  $l" }
if ($r.rc -ne 0) { Stop-Builder "The compiler toolchain doesn't run." "Run Build.bat again and pick 'Repair the toolchain'." }

# ================================================================= 2. disc ====

Start-Step "Your disc"
New-Item -ItemType Directory -Force -Path $DiscDir | Out-Null
$knownSize = $discBytes

$discArg = ""
$needDisc = ($Mode -in @("first", "disc")) -or (-not $Mine) -or (-not $Mine.PSObject.Properties["disc_mode"])
if ((-not $needDisc) -and $Mine.disc_mode -eq "inplace") {
    if (Test-Path $Mine.disc_cue) { $discArg = $Mine.disc_cue; Say "Reading the disc in place: $discArg" }
    else { Say "The disc you used before is gone ($($Mine.disc_cue))." "Yellow"; $needDisc = $true }
}
if ((-not $needDisc) -and $Mine.disc_mode -eq "copy") {
    $cues = @(Get-ChildItem -Path $DiscDir -Filter *.cue -File)
    if ($cues.Count -eq 1) { Say "Using the disc in disc\: $($cues[0].Name)" } else { $needDisc = $true }
}
if ($needDisc -and (-not $Disc) -and $ReadyDisc) {
    $Disc = $ReadyDisc
    Say "Found your disc in disc\: $(Split-Path -Leaf $ReadyDisc)"
}
if ($needDisc) {
    if (-not $Disc) {
        if ($Yes) { Stop-Builder "No disc given." "Pass -Disc <file.cue>." }
        Say "Pick your .cue file in the window that opens."
        $dlg = New-Object System.Windows.Forms.OpenFileDialog
        $dlg.Title = "Dead Ball Zone: pick your disc's .cue file"
        $dlg.Filter = "CD image (*.cue)|*.cue"
        try { $dlg.InitialDirectory = (New-Object -ComObject Shell.Application).NameSpace("shell:Downloads").Self.Path } catch { }
        if ($dlg.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { Stop-Builder "No disc picked." "Run Build.bat again when you have your .cue and .bin." }
        $Disc = $dlg.FileName
    }
    $Disc = [System.IO.Path]::GetFullPath($Disc)
    Write-Log "disc: $Disc"
    if (-not (Test-Path $Disc)) { Stop-Builder "File not found: $Disc" }
    if ([System.IO.Path]::GetExtension($Disc) -ne ".cue") { Stop-Builder "Pick the .cue file." "Only .cue + .bin dumps work (an .iso loses the music and videos)." }
    $files = Get-CueFiles $Disc
    if ($files.Count -ne 1) { Stop-Builder "This .cue lists $($files.Count) files; the USA Dead Ball Zone disc has one .bin." }
    $bin = Join-Path (Split-Path -Parent $Disc) $files[0]
    if (-not (Test-Path $bin)) { Stop-Builder "The .bin named in the .cue isn't next to it: $($files[0])" }
    $binLen = (Get-Item $bin).Length
    if ($binLen -ne $knownSize) {
        Stop-Builder "This is not the supported disc." ("Its .bin is {0:N0} bytes; the USA disc SLUS-00658 (Redump) is {1:N0} bytes. Other regions, patched images and bad dumps don't work." -f $binLen, $knownSize)
    }
    $inside = (Split-Path -Parent $Disc).TrimEnd("\") -ieq $DiscDir.TrimEnd("\")
    # Remove only the copies this builder made earlier; leave anything else alone.
    if ($Mine -and $Mine.PSObject.Properties["disc_files"] -and -not $inside) {
        foreach ($f in @($Mine.disc_files)) { Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $DiscDir $f) }
    }
    if ($InPlace) {
        $others = @(Get-ChildItem -Path $DiscDir -Filter *.cue -File)
        $discArg = $Disc
        Save-Install $State @{ disc_mode = "inplace"; disc_cue = $Disc; disc_files = @() }
        Say "The disc will be read where it is: $Disc"
        if ($others.Count) { Say "Note: disc\ also holds $($others.Count) .cue file(s); the build uses the one you picked." }
    } elseif ($inside) {
        Save-Install $State @{ disc_mode = "copy"; disc_files = @() }
        Say "The disc is already in disc\."
    } else {
        $others = @(Get-ChildItem -Path $DiscDir -File | Where-Object { $_.Extension -in @(".cue", ".bin") })
        if ($others.Count) {
            Stop-Builder "disc\ already holds other disc files." ("Remove them first (they were not copied by this builder): " + (($others | ForEach-Object { $_.Name }) -join ", "))
        }
        $cueDest = Join-Path $DiscDir (Split-Path -Leaf $Disc)
        $binDest = Join-Path $DiscDir (Split-Path -Leaf $bin)
        Say "Copying the disc into disc\ ..."
        $src = [System.IO.File]::OpenRead($bin)
        $dst = [System.IO.File]::Create("$binDest.part")
        try {
            $buf = New-Object byte[] (4MB)
            $done = 0
            while (($k = $src.Read($buf, 0, $buf.Length)) -gt 0) {
                $dst.Write($buf, 0, $k); $done += $k
                Write-Progress -Activity "Copying the disc" -Status ("{0:N0} of {1:N0} MB" -f ($done / 1MB), ($binLen / 1MB)) -PercentComplete ([int](100 * $done / $binLen))
            }
        } finally { $src.Close(); $dst.Close() }
        Write-Progress -Activity "Copying the disc" -Completed
        if ((Get-Item "$binDest.part").Length -ne $binLen) { Stop-Builder "Copying the disc failed (size differs)." }
        Move-Item -Force "$binDest.part" $binDest
        # The copied cue names the .bin by its plain file name, next to it.
        $cueText = (Get-Content -Raw $Disc) -replace '(?im)^(\s*FILE\s+)(?:"[^"]+"|\S+)(\s+\S+\s*)$', ('$1"' + (Split-Path -Leaf $bin) + '"$2')
        [System.IO.File]::WriteAllText($cueDest, $cueText, (New-Object System.Text.UTF8Encoding($false)))
        Save-Install $State @{ disc_mode = "copy"; disc_files = @((Split-Path -Leaf $Disc), (Split-Path -Leaf $bin)) }
        Say ("Copied {0} and its .bin ({1:N0} MB). Your original stays where it is." -f (Split-Path -Leaf $Disc), ($binLen / 1MB))
    }
    $State = Get-State
    $Mine = Get-Install $State
}

# ================================================================ 3. build ====

Start-Step "Building the game"
# A build tree configured with another MSYS2 (moved or re-installed elsewhere) keeps that
# compiler in its CMake cache and would mix two toolchains: configure it again.
$cmakeCache = Join-Path $Root "build-release\CMakeCache.txt"
if (Test-Path $cmakeCache) {
    $cc = Select-String -Path $cmakeCache -Pattern '^CMAKE_C_COMPILER:FILEPATH=(.+)$' | Select-Object -First 1
    $ccPath = if ($cc) { $cc.Matches[0].Groups[1].Value.Trim() -replace "/", "\" } else { "" }
    if (-not $ccPath.StartsWith($Msys + "\", [StringComparison]::OrdinalIgnoreCase)) {
        Write-Log "build tree compiler '$ccPath' is not under ${Msys}: removing the CMake cache"
        Say "The build folder was set up with another toolchain; setting it up again."
        Remove-Item -Force $cmakeCache
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $Root "build-release\CMakeFiles")
    }
}
$stages = @{ "verify" = @(0, 2); "prepare" = @(2, 3); "generate" = @(3, 30); "configure" = @(30, 45); "compile" = @(45, 100) }
$script:stage = "verify"
$script:tail = New-Object System.Collections.Generic.Queue[string]
$onBuild = {
    param($l)
    $script:tail.Enqueue($l); if ($script:tail.Count -gt 40) { [void]$script:tail.Dequeue() }
    $pct = $null
    $sm = [regex]::Match($l, "^== (verify|prepare|generate|configure|compile)")
    if ($sm.Success) {
        $script:stage = $sm.Groups[1].Value
        Write-Host ("  {0} ..." -f $script:stage)
        $pct = $stages[$script:stage][0]
    }
    $nm = [regex]::Match($l, "^\[(\d+)/(\d+)\]")
    if ($nm.Success -and $script:stage -eq "compile") {
        $a = $stages["compile"]
        $pct = [int]($a[0] + ($a[1] - $a[0]) * [double]$nm.Groups[1].Value / [double]$nm.Groups[2].Value)
    }
    if ($l -cmatch "^(ERROR|INTERNAL ERROR)|error:|FAILED:") { Write-Host "  $l" -ForegroundColor Red }
    if ($null -ne $pct) { Write-Progress -Activity "Building Dead Ball Zone" -Status $script:stage -PercentComplete $pct }
}
$cmd = "python tools/build_local.py --log $BuildLogRel"
if ($discArg) { $cmd += " --disc '" + (($discArg -replace "\\", "/") -replace "'", "'\''") + "'" }
$t0 = Get-Date
$rc = Invoke-Msys $cmd "MINGW64" $onBuild
Write-Progress -Activity "Building Dead Ball Zone" -Completed
$buildLog = Join-Path $Root ($BuildLogRel -replace "/", "\")
if (Test-Path $buildLog) {
    $txt = Get-Content -Raw -Encoding UTF8 $buildLog
    [System.IO.File]::WriteAllText($buildLog, (Hide-Personal $txt), (New-Object System.Text.UTF8Encoding($false)))
}
if ($rc -ne 0) {
    $last = ($script:tail.ToArray() | Select-Object -Last 15) -join "`n"
    $cause = "The build failed."
    if ($script:tail.ToArray() -match "not the USA|digest|verify disc failed") { $cause = "The disc check failed: this is not the supported USA disc (SLUS-00658)." }
    elseif ($script:tail.ToArray() -match "No space left|disk full") { $cause = "The disk is full." }
    elseif ($script:tail.ToArray() -match "Permission denied|Access is denied") { $cause = "A file was blocked (often an antivirus); see docs\builder.md." }
    Say $last
    Stop-Builder $cause "Build log: $buildLog"
}
Save-Install $State @{ version = $Version; last_build = (Get-Date -Format "s") }
Say ("Built in {0:N0} min: {1}" -f ((Get-Date) - $t0).TotalMinutes, $Exe) "Green"

# Memory cards and settings from an older install (a new release in a new folder).
$from = $ImportFrom
if ((-not $from) -and (-not $Yes)) {
    $prev = @(@($State.installs) | Where-Object { $_.root -ne $Root -and (Test-Path (Join-Path $_.root "saves")) })
    if ($prev.Count -and -not (Test-Path (Join-Path $Root "saves"))) {
        $cand = $prev[-1].root
        if (Ask "Copy your memory cards and settings from $cand ?") { $from = $cand }
    }
}
if ($from) {
    foreach ($rel in @("saves", "build-release\settings.toml", "build-release\keybinds.ini", "build-release\mods\state.toml")) {
        $s = Join-Path $from $rel
        if (Test-Path $s) {
            $d = Join-Path $Root $rel
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $d) | Out-Null
            Copy-Item -Recurse -Force $s (Split-Path -Parent $d)
            Say "Copied $rel from $from"
        }
    }
}

# ============================================================= 4. shortcut ====

Start-Step "Desktop shortcut"
if ($NoShortcut) { Say "Skipped (-NoShortcut)." }
else {
    $desk = [Environment]::GetFolderPath("Desktop")
    $lnk = Join-Path $desk $ShortcutName
    $wsh = New-Object -ComObject WScript.Shell
    if (Test-Path $lnk) {
        $ex = $wsh.CreateShortcut($lnk)
        if (-not ($ex.Description -like "$ShortcutTag*")) { $lnk = Join-Path $desk "Dead Ball Zone (Recompiled).lnk" }
    }
    $sc = $wsh.CreateShortcut($lnk)
    $sc.TargetPath = $Exe
    $sc.WorkingDirectory = (Split-Path -Parent $Exe)
    $sc.IconLocation = "$Exe,0"
    $sc.Description = "$ShortcutTag $Version ($Root)"
    $sc.Save()
    Say "Created: $lnk"
}

# =============================================================== 5. done ====

Start-Step "Done"
Say ("Dead Ball Zone is ready ({0:N0} min in all)." -f ((Get-Date) - $Started).TotalMinutes) "Green"
Say "Game: $Exe"
Say "Your memory cards are in $(Join-Path $Root 'saves'); settings in docs\running.md."
if ((-not $NoStart) -and (-not $Yes) -and (Ask "Start the game now?")) {
    Start-Process -FilePath $Exe -WorkingDirectory (Split-Path -Parent $Exe)
}
exit 0
