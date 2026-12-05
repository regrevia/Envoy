# Envoy one-command installer for the three agent hosts, Windows host side.
#
#   irm https://raw.githubusercontent.com/regrevia/Envoy/main/integrations/install.ps1 | iex
#   powershell -ExecutionPolicy Bypass -File install.ps1 claude-code
#   powershell -ExecutionPolicy Bypass -File install.ps1 codex
#
# Same contract as install.sh: one private pinned runtime, then the host plugin,
# then whichever capability downloads the profile asks for. With no argument it
# installs every host it can detect.
#
# Environment overrides:
#   ENVOY_VERSION       runtime version to install (default: release manifest)
#   ENVOY_HOME          private runtime root (default: %LOCALAPPDATA%\envoy-dsh\runtime)
#   ENVOY_UV_HOME       where the self-fetched uv binary is cached (default: %LOCALAPPDATA%\envoy-dsh\tools\uv)
#   ENVOY_RUNTIME_BIN   explicit runtime to reuse instead of installing one
#   ENVOY_PROFILE       minimal | standard | full (default: full)
#                       full (default): runtime (about 180 MB) + Chromium (about
#                        683 MB) + Whisper base weights (about 141 MB), about
#                        1.0 GB; every capability works offline after install
#                       standard: runtime + Chromium, about 860 MB
#                       minimal: runtime only, about 180 MB, for CI and containers
#                       standard: runtime + Chromium, about 860 MB
#                       full: runtime + Chromium + Whisper base, nothing downloads
#                        on first use
#   ENVOY_SETUP_BROWSER override the profile's browser step: 1 download, 0 skip
#   ENVOY_SETUP_MEDIA   override the profile's speech-recognition step: 1 setup, 0 skip
#   ENVOY_ASR_MODEL     Whisper model the full profile prefetches (default: base)
#   DSH_PROFILE         Harness profile for the DSH bundle (default: web)
#   ENVOY_DRY_RUN=1     print the commands instead of running them
#
# Verified on a real Windows host: `install.ps1 skill` provisions a
# pinned runtime, writes a UTF-8 pin under ENVOY_HOME, and `envoy doctor` reports
# `pinned`. CI runs no PowerShell, so scripts/check_installer_offline.sh still
# covers only the POSIX script; the ps1 regression tests live in
# tests/cli/test_installer_ps1_static.py (static) plus this real-host run.

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Target = "",
    [string]$Profile = ""
)

$ErrorActionPreference = "Stop"

# One place for both default URLs and the push host, so a fork only sets ENVOY_REPO.
$Script:Repo = if ($env:ENVOY_REPO) { $env:ENVOY_REPO } else { "regrevia/Envoy" }
$Script:ManifestUrl = if ($env:ENVOY_MANIFEST_URL) { $env:ENVOY_MANIFEST_URL } else {
    "https://raw.githubusercontent.com/$($Script:Repo)/main/integrations/release-manifest.json"
}
# The release root is a single value so a mirror can serve the same layout;
# the default is the public GitHub path, unchanged.
$Script:ReleasesBase = if ($env:ENVOY_RELEASES_BASE) { $env:ENVOY_RELEASES_BASE } else {
    "https://github.com/$($Script:Repo)/releases/download"
}
$Script:RuntimeHome = if ($env:ENVOY_HOME) { $env:ENVOY_HOME } else { Join-Path $env:LOCALAPPDATA "envoy-dsh\runtime" }
$Script:RuntimeBin = Join-Path $Script:RuntimeHome "Scripts\envoy.exe"
# The pin must land where `envoy doctor` looks: install_state.pin_file() is
# <ENVOY_HOME>/runtime-path when ENVOY_HOME is set, else ~/.envoy/runtime-path.
# Writing it to a fixed ~/.envoy would make doctor report `unpinned` for anyone
# who relocates the runtime with ENVOY_HOME.
$Script:EnvoyHome = if ($env:ENVOY_HOME) { $env:ENVOY_HOME } else { Join-Path $HOME ".envoy" }
# The uv binary is a tool, not the runtime: it must never sit inside the venv
# target, or uv refuses to create the venv in a non-empty directory (and the
# wipe of a half-written runtime used to delete it right after the download).
$Script:UvHome = if ($env:ENVOY_UV_HOME) { $env:ENVOY_UV_HOME }
    elseif ($env:ENVOY_HOME) { Join-Path (Split-Path -Parent $env:ENVOY_HOME) "envoy-uv" }
    else { Join-Path $env:LOCALAPPDATA "envoy-dsh\tools\uv" }
$Script:RuntimePin = if ($env:ENVOY_RUNTIME_PIN) { $env:ENVOY_RUNTIME_PIN } else { Join-Path $Script:EnvoyHome "runtime-path" }
$Script:ShimDir = Join-Path $Script:EnvoyHome "bin"
$Script:DshProfile = if ($env:DSH_PROFILE) { $env:DSH_PROFILE } else { "web" }
$Script:DryRun = ($env:ENVOY_DRY_RUN -eq "1")
# Three profiles, one axis: how much optional surface is provisioned up front.
# The default is full: runtime, Chromium and the Whisper base weights all arrive
# here, so the install ends with every capability working offline and the first
# link never waits. minimal keeps the runtime alone for CI and containers, where
# the two large artifacts are fetched the first time a capability is needed.
$Script:Profile = if ($Profile) { $Profile.ToLowerInvariant() } elseif ($env:ENVOY_PROFILE) { $env:ENVOY_PROFILE.ToLowerInvariant() } else { "full" }
$Script:SetupBrowser = if ($env:ENVOY_SETUP_BROWSER) { $env:ENVOY_SETUP_BROWSER } elseif ($Script:Profile -eq "minimal") { "0" } else { "1" }
$Script:SetupMedia = if ($env:ENVOY_SETUP_MEDIA) { $env:ENVOY_SETUP_MEDIA } elseif ($Script:Profile -eq "full") { "1" } else { "0" }
$Script:AsrModel = if ($env:ENVOY_ASR_MODEL) { $env:ENVOY_ASR_MODEL } else { "base" }
$Script:RuntimeVersion = ""
# A profile that promises Chromium or Whisper and leaves them missing has not
# installed: the user would meet that download on their first link instead.
$Script:CapabilityMissing = $false

function Stop-Install {
    param([string]$Message)
    Write-Host "envoy install: $Message" -ForegroundColor Red
    exit 1
}

# Runs a native command, or prints it when ENVOY_DRY_RUN=1. Native stderr from
# the host CLIs is noise we do not want to turn into a terminating error.
function Invoke-Step {
    param([string]$FilePath, [string[]]$Arguments = @())
    if ($Script:DryRun) {
        Write-Host ("  + {0} {1}" -f $FilePath, ($Arguments -join " "))
        return
    }
    $display = "$FilePath $($Arguments -join ' ')"
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        Write-Host "envoy install: failed: $display" -ForegroundColor Yellow
        throw "command failed: $display"
    }
}

function Resolve-EnvoyVersion {
    if ($env:ENVOY_VERSION) { return $env:ENVOY_VERSION }
    try {
        $manifest = Invoke-RestMethod -Uri $Script:ManifestUrl -UseBasicParsing -TimeoutSec 20
    } catch {
        Stop-Install "could not read the release manifest; set ENVOY_VERSION"
    }
    if (-not $manifest.version) { Stop-Install "the release manifest has no version; set ENVOY_VERSION" }
    return [string]$manifest.version
}

function Test-VersionAtLeast {
    param([string]$Current, [string]$Required)
    if ($Current -eq $Required) { return $true }
    $left = $Current.Split(".")
    $right = $Required.Split(".")
    for ($i = 0; $i -lt [Math]::Max($left.Length, $right.Length); $i++) {
        $a = if ($i -lt $left.Length) { [int]$left[$i] } else { 0 }
        $b = if ($i -lt $right.Length) { [int]$right[$i] } else { 0 }
        if ($a -ne $b) { return $a -gt $b }
    }
    return $true
}

# `envoy --version` prints "envoy <version>"; anything unparsable is unknown.
function Get-RuntimeVersion {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return "" }
    try {
        $raw = & $Path --version 2>$null
    } catch {
        return ""
    }
    if (-not $raw) { return "" }
    $match = [regex]::Match([string]$raw, "\b([0-9]+(\.[0-9]+)+)\b")
    if ($match.Success) { return $match.Groups[1].Value }
    return ""
}

function Get-PinnedRuntime {
    if (-not (Test-Path -LiteralPath $Script:RuntimePin)) { return "" }
    $candidate = (Get-Content -LiteralPath $Script:RuntimePin -TotalCount 1)
    if ($candidate -and (Test-Path -LiteralPath $candidate)) { return [string]$candidate }
    return ""
}

# Writes a small text file as UTF-8 without BOM. `Set-Content -Encoding ASCII`
# turned `C:\Users\张三\...` into `C:\Users\??\...`, so a Chinese user name or a
# non-ASCII ENVOY_HOME produced a pin/shim that pointed at a path that cannot
# exist. The CLI reads the pin back as UTF-8, so write UTF-8 without BOM (a BOM
# would survive .strip() as a stray U+FEFF in the recorded path).
function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $encoding)
}

function Set-PinnedRuntime {
    param([string]$Path)
    if ($Script:DryRun) {
        Write-Host ("  + pin {0} -> {1}" -f $Path, $Script:RuntimePin)
        return
    }
    $parent = Split-Path -Parent $Script:RuntimePin
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Write-Utf8NoBom $Script:RuntimePin ($Path + "`n")
}

# Every host-facing step resolves the binary through here, so the plugin and the
# runtime that serves it are the same one.
function Get-EnvoyBinary {
    $pinned = Get-PinnedRuntime
    if ($pinned) { return $pinned }
    if (Test-Path -LiteralPath $Script:RuntimeBin) { return $Script:RuntimeBin }
    # In a dry run nothing is written, so the runtime file does not exist yet and
    # an older `envoy` on PATH must not be mistaken for the one we planned. Return
    # the planned target so dry-run never dies on a runtime it deliberately did
    # not install (the POSIX script's envoy_binary has no such dead end).
    if ($Script:DryRun) { return $Script:RuntimeBin }
    $onPath = Get-Command envoy -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    Stop-Install "no envoy runtime found; run the installer without a host argument first"
}

function Confirm-Checksum {
    param([string]$Path, [string]$FileName)
    $sumsUrl = "$($Script:ReleasesBase)/v$($Script:RuntimeVersion)/SHA256SUMS"
    $sums = Join-Path ([System.IO.Path]::GetTempPath()) ("envoy-sums-" + [guid]::NewGuid().ToString("N"))
    try {
        try {
            Invoke-WebRequest -Uri $sumsUrl -OutFile $sums -UseBasicParsing -TimeoutSec 60
        } catch {
            Write-Warning "checksum unavailable for $FileName (SHA256SUMS not reachable); continuing unverified"
            return
        }
        $line = Get-Content -LiteralPath $sums | Where-Object { $_ -match [regex]::Escape($FileName) } | Select-Object -First 1
        if (-not $line) { Stop-Install "SHA256SUMS has no entry for $FileName" }
        $expected = ($line -split "\s+")[0].ToLowerInvariant()
        $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) { Stop-Install "checksum mismatch for $FileName" }
    } finally {
        if (Test-Path -LiteralPath $sums) { Remove-Item -LiteralPath $sums -Force -ErrorAction SilentlyContinue }
    }
}

$Script:UvVersion = "0.13.6"
$Script:UvRelease = if ($env:ENVOY_UV_BASE) { $env:ENVOY_UV_BASE } else {
    "https://github.com/astral-sh/uv/releases/download"
}

# The wheel needs a Python, and Windows has none by default. uv is its own Python
# manager, so a machine with neither has to fail before anything else can help:
# fetch it the same way the runtime wheel is fetched, verified against the
# release's own .sha256, into a cache the next run reuses.
function Ensure-Uv {
    $onPath = Get-Command uv -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "aarch64" } else { "x86_64" }
    $asset = "uv-$arch-pc-windows-msvc.zip"
    $cached = Join-Path $Script:UvHome "$($Script:UvVersion)\uv.exe"
    if (Test-Path -LiteralPath $cached) { return $cached }
    if ($Script:DryRun) {
        Write-Host ("  + download {0}/{1}/{2}" -f $Script:UvRelease, $Script:UvVersion, $asset)
        return "uv"
    }
    Write-Host "envoy install: fetching uv $($Script:UvVersion) (no Python on this machine)"
    $work = Join-Path ([System.IO.Path]::GetTempPath()) ("envoy-uv-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    try {
        $archive = Join-Path $work $asset
        $baseUrl = "$($Script:UvRelease)/$($Script:UvVersion)/$asset"
        try {
            Invoke-WebRequest -Uri $baseUrl -OutFile $archive -UseBasicParsing -TimeoutSec 300
        } catch {
            Stop-Install "could not download uv ($asset): $($_.Exception.Message)"
        }
        $sumFile = Join-Path $work "$asset.sha256"
        try {
            Invoke-WebRequest -Uri "$baseUrl.sha256" -OutFile $sumFile -UseBasicParsing -TimeoutSec 60
            $expected = ((Get-Content -LiteralPath $sumFile -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
            $actual = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actual -ne $expected) { Stop-Install "uv download failed its SHA-256 check ($asset)" }
        } catch {
            Stop-Install "could not verify uv ($asset): $($_.Exception.Message)"
        }
        Expand-Archive -LiteralPath $archive -DestinationPath $work -Force
        $extracted = Join-Path $work "uv.exe"
        if (-not (Test-Path -LiteralPath $extracted)) { Stop-Install "uv archive did not contain uv.exe" }
        New-Item -ItemType Directory -Path (Split-Path -Parent $cached) -Force | Out-Null
        Copy-Item -LiteralPath $extracted -Destination $cached -Force
        return $cached
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Get-RawUserPath {
    # The raw (unexpanded) user PATH. [Environment]::GetEnvironmentVariable
    # expands %VARS%, and writing an expanded value back would freeze them, which
    # is the same damage as the REG_SZ downgrade below.
    try {
        $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment")
        if ($key) {
            $raw = $key.GetValue("Path", $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            $kind = "REG_SZ"
            if ($null -ne $key.GetValueKind("Path") -and $key.GetValueKind("Path") -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) {
                $kind = "REG_EXPAND_SZ"
            }
            $key.Close()
            if ($null -ne $raw) { return @([string]$raw, $kind) }
        }
    } catch { }
    # No registry value yet (or the read failed): the expanded value is all we have.
    return @([string][Environment]::GetEnvironmentVariable("Path", "User"), "REG_SZ")
}

# Pure helper: append a directory to a `;`-separated PATH value. No I/O, so the
# merge rule (no duplicates, no empty segments, no double separators) can be
# checked without touching a real user environment.
function Join-PathValue {
    param([string]$Current, [string]$Directory)
    $parts = @()
    if ($Current) { $parts = @($Current -split ";" | Where-Object { $_ }) }
    if ($parts -contains $Directory) { return ($parts -join ";") }
    return ((@($parts) + $Directory) -join ";")
}

function Add-ToUserPath {
    param([string]$Directory)
    $state = Get-RawUserPath
    $current = $state[0]
    $kind = $state[1]
    $parts = @()
    if ($current) { $parts = @($current -split ";" | Where-Object { $_ }) }
    if ($parts -notcontains $Directory) {
        $updated = Join-PathValue $current $Directory
        # [Environment]::SetEnvironmentVariable writes REG_SZ, which downgrades a
        # REG_EXPAND_SZ user PATH to a plain string: the user's `%USERPROFILE%`,
        # `%JAVA_HOME%` etc. would be frozen to their current expansion. Write the
        # value back through reg.exe with the type the key already has, staying
        # REG_EXPAND_SZ when it was. reg.exe lives in System32 on every Windows host.
        $reg = Join-Path $env:SystemRoot "System32\reg.exe"
        & $reg add "HKCU\Environment" /v Path /t $kind /d $updated /f | Out-Null
        if ($LASTEXITCODE -ne 0) {
            # Fallback only if reg.exe is unavailable; this is the lossy path.
            [Environment]::SetEnvironmentVariable("Path", $updated, "User")
        }
        Write-Host "envoy install: added $Directory to the user PATH (open a new terminal)"
    }
}

# The two plugin hosts spawn a bare `envoy`; a .cmd shim avoids symlink
# privileges and points at the pinned runtime rather than a copy.
function Set-ExposedRuntime {
    $binary = Get-EnvoyBinary
    if ($Script:DryRun) {
        Write-Host ("  + shim {0} -> {1}" -f (Join-Path $Script:ShimDir "envoy.cmd"), $binary)
        return
    }
    if (-not (Test-Path -LiteralPath $Script:ShimDir)) {
        New-Item -ItemType Directory -Path $Script:ShimDir -Force | Out-Null
    }
    $shim = Join-Path $Script:ShimDir "envoy.cmd"
    # `cmd.exe` parses a .cmd in the console (OEM) code page, so an ASCII write
    # turned `C:\Users\张三\...` into `C:\Users\??\...` and the shim could never
    # start. Write with the OEM code page cmd will actually use. Note that
    # [Text.Encoding]::Default is UTF-8 under .NET Core (PowerShell 7), so it is
    # NOT the right encoding here; Encoding.GetEncoding(0) is also UTF-8 there.
    $oem = try {
        [System.Text.Encoding]::GetEncoding(
            [System.Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
    } catch {
        [System.Text.Encoding]::ASCII
    }
    $content = "@echo off`r`n`"$binary`" %*`r`n"
    [System.IO.File]::WriteAllText($shim, $content, $oem)
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath -or ($userPath -split ";" -notcontains $Script:ShimDir)) {
        Add-ToUserPath $Script:ShimDir
    }
}

function Install-Runtime {
    param([string]$Version)
    $wheel = "envoy_cli-$Version-py3-none-any.whl"
    $url = "$($Script:ReleasesBase)/v$Version/$wheel"
    Write-Host "envoy install: runtime $Version -> $($Script:RuntimeHome)"
    if ($Script:DryRun) {
        Write-Host ("  + venv {0}" -f $Script:RuntimeHome)
        Write-Host ("  + download {0}" -f $url)
        Write-Host ("  + pip install {0}" -f $wheel)
        Set-PinnedRuntime $Script:RuntimeBin
        return
    }
    # A runtime home with no interpreter is a half-written venv; wipe it before
    # uv is fetched, because the uv cache lives under the same home and would be
    # deleted right after the download.
    $pythonOk = Test-Path -LiteralPath (Join-Path $Script:RuntimeHome "Scripts\python.exe")
    if (-not $pythonOk -and (Test-Path -LiteralPath $Script:RuntimeHome)) {
        Remove-Item -LiteralPath $Script:RuntimeHome -Recurse -Force
    }
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) {
        $bootstrapped = Ensure-Uv
        if ($bootstrapped -and $bootstrapped -ne "uv") {
            $uv = [pscustomobject]@{ Source = $bootstrapped }
            $env:PATH = (Split-Path -Parent $bootstrapped) + ";" + $env:PATH
        }
    }
    if ($uv) {
        if (-not $pythonOk) {
            Invoke-Step $uv.Source @("venv", "--quiet", "--python", "3.11", $Script:RuntimeHome)
        }
        # Download and verify before installing, so the uv path gets the same
        # SHA256SUMS gate as the python path (it previously piped the URL straight
        # to uv, which never checked the digest). The unique part is a directory:
        # renaming the file breaks the wheel filename pip/uv parse.
        $tmpUvDir = Join-Path ([System.IO.Path]::GetTempPath()) ("envoy-dl-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tmpUvDir -Force | Out-Null
        $tmpUv = Join-Path $tmpUvDir $wheel
        try {
            Invoke-WebRequest -Uri $url -OutFile $tmpUv -UseBasicParsing -TimeoutSec 300
            Confirm-Checksum $tmpUv $wheel
            Invoke-Step $uv.Source @("pip", "install", "--quiet", "--python", (Join-Path $Script:RuntimeHome "Scripts\python.exe"), $tmpUv)
        } finally {
            Remove-Item -LiteralPath $tmpUvDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    } else {
        $python = Get-Command python -ErrorAction SilentlyContinue
        if (-not $python) { Stop-Install "neither uv nor python is available; install Python 3.11+ (or uv) and re-run" }
        if (-not $pythonOk) {
            Invoke-Step $python.Source @("-m", "venv", $Script:RuntimeHome)
        }
        $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("envoy-dl-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null
        $tmp = Join-Path $tmpDir $wheel
        try {
            Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing -TimeoutSec 300
            Confirm-Checksum $tmp $wheel
            Invoke-Step (Join-Path $Script:RuntimeHome "Scripts\python.exe") @("-m", "pip", "install", "--quiet", "--upgrade", $tmp)
        } finally {
            Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    if (-not (Test-Path -LiteralPath $Script:RuntimeBin)) { Stop-Install "runtime install finished without $($Script:RuntimeBin)" }
    Set-PinnedRuntime $Script:RuntimeBin
    Set-ExposedRuntime
}

# Chromium takes a minute or two. standard/full fetch it here so the first link
# never waits; minimal leaves it to `envoy browser setup`, and the capability
# error names that command instead of reporting a failed page.
function Provision-Browser {
    param([string]$Binary)
    if ($Script:SetupBrowser -ne "1") {
        Write-Host "envoy install: skipped browser setup (profile $($Script:Profile)); Chromium (about 683 MB) is fetched by ``envoy browser setup`` the first time a page needs it"
        return
    }
    Write-Host "envoy install: browser runtime (one-time, about 1-2 minutes)"
    try {
        Invoke-Step $Binary @("browser", "setup")
    } catch {
        Write-Host "envoy install: browser setup did not finish; run ``envoy browser setup`` later" -ForegroundColor Yellow
    }
}

# Speech recognition is the only base capability whose weights are not in the
# wheel. full prefetches them so the first audio or subtitle-less video never
# waits; minimal leaves them to `envoy asr install --model base`. The command
# behind this probes the engine first: whisper.cpp machines get the GGML file
# (about 141 MB), everything else the torch stack.
function Provision-Media {
    param([string]$Binary)
    if ($Script:SetupMedia -ne "1") {
        Write-Host "envoy install: skipped speech recognition (profile $($Script:Profile)); the Whisper weights (about 141 MB for base) are fetched by ``envoy asr install --model $($Script:AsrModel)`` the first time audio needs them"
        return
    }
    Write-Host "envoy install: speech recognition (Whisper $($Script:AsrModel), one-time; about 141 MB with whisper.cpp, more without it)"
    try {
        Invoke-Step $Binary @("asr", "install", "--model", $Script:AsrModel)
    } catch {
        Write-Host "envoy install: speech recognition did not finish; run ``envoy asr install --model $($Script:AsrModel)`` later" -ForegroundColor Yellow
    }
}

# Provisioning belongs to the profile, not to the runtime-install branch: a host
# already on PATH means no wheel is installed, and the tier the user picked would
# otherwise never be applied. Both steps are idempotent, so a re-run repairs.
function Ensure-Profile {
    $binary = Get-EnvoyBinary
    Provision-Browser $binary
    Provision-Media $binary
}

function Confirm-Runtime {
    $version = Resolve-EnvoyVersion
    $Script:RuntimeVersion = $version

    # One runtime, one absolute path: a pinned runtime wins over PATH so a stale
    # envoy earlier in PATH cannot hijack the plugin later.
    $pinned = Get-PinnedRuntime
    if ($pinned) {
        $current = Get-RuntimeVersion $pinned
        if ($current -and (Test-VersionAtLeast $current $version)) {
            Write-Host "envoy install: using envoy $current from $pinned (pinned)"
            return
        }
        Write-Host "envoy install: pinned envoy $(if ($current) { $current } else { 'unknown' }) is older than $version" -ForegroundColor Yellow
    }

    if ($env:ENVOY_RUNTIME_BIN) {
        $current = Get-RuntimeVersion $env:ENVOY_RUNTIME_BIN
        if (-not $current) { Stop-Install "ENVOY_RUNTIME_BIN=$($env:ENVOY_RUNTIME_BIN) is not runnable" }
        if (-not (Test-VersionAtLeast $current $version)) {
            Stop-Install "ENVOY_RUNTIME_BIN is envoy $current, older than $version"
        }
        Set-PinnedRuntime $env:ENVOY_RUNTIME_BIN
        Write-Host "envoy install: using envoy $current from $($env:ENVOY_RUNTIME_BIN) (ENVOY_RUNTIME_BIN)"
        return
    }

    $current = Get-RuntimeVersion $Script:RuntimeBin
    if ($current -and (Test-VersionAtLeast $current $version)) {
        Set-PinnedRuntime $Script:RuntimeBin
        Write-Host "envoy install: using envoy $current from $($Script:RuntimeBin)"
        Set-ExposedRuntime
        return
    }

    $onPath = Get-Command envoy -ErrorAction SilentlyContinue
    if ($onPath) {
        $current = Get-RuntimeVersion $onPath.Source
        if ($current -and (Test-VersionAtLeast $current $version)) {
            Set-PinnedRuntime $onPath.Source
            Write-Host "envoy install: using envoy $current from $($onPath.Source) (on PATH)"
            return
        }
        Write-Host "envoy install: envoy $(if ($current) { $current } else { 'unknown' }) on PATH is older than $version; installing the private runtime" -ForegroundColor Yellow
    }

    Install-Runtime $version
}

function Find-Dsh {
    if ($env:DSH_CLI -and (Test-Path -LiteralPath $env:DSH_CLI)) { return $env:DSH_CLI }
    $onPath = Get-Command dsh -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
        (Join-Path $env:ProgramFiles "DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return ""
}

function Install-Dsh {
    $dsh = Find-Dsh
    if (-not $dsh) { Stop-Install "the dsh CLI was not found; install DeepSeek Harness Desktop, or set DSH_CLI to its dsh binary" }
    Write-Host "envoy install: DeepSeek Harness bundle (profile $($Script:DshProfile))"
    $tarball = "$($Script:ReleasesBase)/v$($Script:RuntimeVersion)/envoy-dsh-$($Script:RuntimeVersion).tgz"
    Invoke-Step $dsh @("plugin", "--profile", $Script:DshProfile, "add", $tarball)
    Write-Host "Restart DeepSeek Harness so the bundle mounts."
    Confirm-Health
}

function Install-ClaudeCode {
    if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { Stop-Install "the claude CLI is not on PATH; install Claude Code first" }
    Write-Host "envoy install: Claude Code plugin"
    Invoke-Step "claude" @("plugin", "marketplace", "add", "$Script:Repo")
    Invoke-Step "claude" @("plugin", "install", "envoy@envoy")
    Write-Host "Restart Claude Code, or run /plugin to confirm Envoy is enabled."
    Confirm-Health
}

function Install-Codex {
    if (-not (Get-Command codex -ErrorAction SilentlyContinue)) { Stop-Install "the codex CLI is not on PATH; install Codex first" }
    Write-Host "envoy install: Codex plugin"
    Invoke-Step "codex" @("plugin", "marketplace", "add", "https://github.com/$($Script:Repo).git")
    Invoke-Step "codex" @("plugin", "add", "envoy@envoy")
    Write-Host "envoy install: Codex prompt hook"
    Invoke-Step (Get-EnvoyBinary) @("hook", "install", "--host", "codex")
    Write-Host "Restart Codex so the plugin and hook load."
    Confirm-Health
}

# Hosts that only take an MCP server have no plugin manager, so the install is
# one JSON entry merged into their existing config.
function Install-Mcp {
    $binary = Get-EnvoyBinary
    Write-Host "envoy install: MCP entry -> $binary"
    if ($Script:DryRun) {
        Write-Host "  + add mcpServers.envoy to each detected host config"
        return
    }
    $candidates = @(
        (Join-Path $env:APPDATA "Claude\claude_desktop_config.json"),
        (Join-Path $HOME ".cursor\mcp.json"),
        (Join-Path $HOME ".codeium\windsurf\mcp_config.json")
    )
    $wrote = @()
    foreach ($path in $candidates) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        try {
            $raw = Get-Content -LiteralPath $path -Raw
            $data = if ($raw) { $raw | ConvertFrom-Json } else { [pscustomobject]@{} }
        } catch {
            Write-Host "envoy install: skipped $path (invalid JSON)" -ForegroundColor Yellow
            continue
        }
        if (-not $data.PSObject.Properties["mcpServers"]) {
            $data | Add-Member -MemberType NoteProperty -Name "mcpServers" -Value ([pscustomobject]@{})
        }
        $entry = [pscustomobject]@{ command = $binary; args = @("mcp") }
        $data.mcpServers | Add-Member -MemberType NoteProperty -Name "envoy" -Value $entry -Force
        $stamp = (Get-Date).ToString("yyyyMMddHHmmss")
        Copy-Item -LiteralPath $path -Destination "$path.envoy-$stamp" -Force
        $data | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $path -Encoding UTF8
        $wrote += $path
    }
    if ($wrote.Count -gt 0) {
        foreach ($path in $wrote) { Write-Host "envoy install: wrote $path" }
    } else {
        $template = Join-Path $HOME ".envoy\mcp.json"
        $parent = Split-Path -Parent $template
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        [pscustomobject]@{ mcpServers = [pscustomobject]@{ envoy = [pscustomobject]@{ command = $binary; args = @("mcp") } } } |
            ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $template -Encoding UTF8
        Write-Host "envoy install: no host config found; template written to $template"
    }
    Write-Host "Restart the host so it launches the envoy MCP server."
}

function Install-Skill {
    $dest = if ($env:ENVOY_SKILL_DIR) { $env:ENVOY_SKILL_DIR } else { Join-Path $HOME ".envoy\skill\envoy" }
    $url = "$($Script:ReleasesBase)/v$($Script:RuntimeVersion)/envoy-skill.zip"
    Write-Host "envoy install: skill -> $dest"
    if ($Script:DryRun) {
        Write-Host ("  + download {0}" -f $url)
        Write-Host ("  + expand to {0}" -f $dest)
        return
    }
    $zip = Join-Path ([System.IO.Path]::GetTempPath()) ("envoy-skill-" + [guid]::NewGuid().ToString("N") + ".zip")
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -TimeoutSec 120
    Confirm-Checksum $zip "envoy-skill.zip"
    if (-not (Test-Path -LiteralPath $dest)) { New-Item -ItemType Directory -Path $dest -Force | Out-Null }
    Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    Write-Host "Point the host at $dest, then restart it."
}

# A finished install that cannot read a page is still a failed install.
function Confirm-Health {
    $binary = Get-EnvoyBinary
    if ($Script:DryRun) {
        Write-Host "  + envoy doctor --json"
        return
    }
    try {
        $raw = & $binary doctor --json 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $raw) { throw "doctor failed" }
        $data = $raw | ConvertFrom-Json -ErrorAction Stop
    } catch {
        Stop-Install "install incomplete: could not read runtime health; run envoy doctor --json"
    }
    $version = if ($data.cli_version) { $data.cli_version } elseif ($data.version) { $data.version } else { "unknown" }
    $protocol = if ($data.protocol_version) { $data.protocol_version } else { "unknown" }
    $browser = if ($data.runtime.browser.ready) { "ready" } else { "missing: envoy browser setup" }
    $model = if ($data.runtime.asr_model) { $data.runtime.asr_model } else { "base" }
    $asr = if ($data.runtime.asr_model_available) { "ready" } else { "missing: run envoy asr install --model $model" }
    Write-Host "envoy install: runtime $version, protocol $protocol, browser $browser, asr $asr"
    $needed = @()
    if ($Script:SetupBrowser -eq "1" -and -not $data.runtime.browser.ready) { $needed += "browser runtime: envoy browser setup" }
    if ($Script:SetupMedia -eq "1" -and -not $data.runtime.asr_model_available) { $needed += "speech recognition: envoy asr install --model $model" }
    if ($needed.Count -gt 0) {
        Write-Host "envoy install: install incomplete, still missing $($needed -join ' and ')" -ForegroundColor Red
        $Script:CapabilityMissing = $true
    }
    $install = $data.runtime.install
    if ($install -and $install.status -and $install.status -ne "pinned") {
        $pinned = if ($install.pinned_runtime) { $install.pinned_runtime } else { "none" }
        $onPath = if ($install.path_envoy) { $install.path_envoy } else { "none" }
        Write-Host "envoy install: install state $($install.status): pinned $pinned, PATH runs $onPath; rerun install.ps1 if that is wrong" -ForegroundColor Yellow
    }
}

function Install-Auto {
    Confirm-Runtime
    Ensure-Profile
    $installed = $false
    if (Find-Dsh) { Install-Dsh; $installed = $true }
    if (Get-Command claude -ErrorAction SilentlyContinue) { Install-ClaudeCode; $installed = $true }
    if (Get-Command codex -ErrorAction SilentlyContinue) { Install-Codex; $installed = $true }
    if (-not $installed) {
        Write-Host "envoy install: no host CLI detected; writing the MCP entry instead" -ForegroundColor Yellow
        Install-Mcp
    }
    Confirm-Health
}

if ($Script:Profile -notin @("minimal", "standard", "full")) {
    Write-Host "envoy install: unknown profile '$($Script:Profile)'; expected minimal, standard or full" -ForegroundColor Red
    exit 2
}

$command = if ($Target) { $Target.ToLowerInvariant() } else { "" }
switch ($command) {
    "" { Install-Auto }
    "auto" { Install-Auto }
    "all" { Install-Auto }
    "dsh" { Confirm-Runtime; Ensure-Profile; Install-Dsh; Confirm-Health }
    "claude-code" { Confirm-Runtime; Ensure-Profile; Install-ClaudeCode; Confirm-Health }
    "claude" { Confirm-Runtime; Ensure-Profile; Install-ClaudeCode; Confirm-Health }
    "codex" { Confirm-Runtime; Ensure-Profile; Install-Codex; Confirm-Health }
    "mcp" { Confirm-Runtime; Ensure-Profile; Install-Mcp; Confirm-Health }
    "skill" { Confirm-Runtime; Ensure-Profile; Install-Skill; Confirm-Health }
    "path" {
        $pinned = Get-PinnedRuntime
        if ($pinned) { Write-Host $pinned }
        elseif (Test-Path -LiteralPath $Script:RuntimeBin) { Write-Host $Script:RuntimeBin }
        else { Stop-Install "no runtime installed yet; run install.ps1 first" }
    }
    "help" { Get-Help $PSCommandPath }
    "-h" { Get-Help $PSCommandPath }
    "--help" { Get-Help $PSCommandPath }
    default {
        Write-Host "usage: install.ps1 [-Profile minimal|standard|full] [dsh|claude-code|codex|mcp|skill|all|path]" -ForegroundColor Red
        exit 2
    }
}

if ($Script:CapabilityMissing) {
    Stop-Install "install incomplete: run the command above, then this installer again"
}
