<#
Build Xbox Drive Manager: portable EXE + folder build + Windows Setup installer.

Usage:
    .\build-release.ps1                 # portable EXE + folder build + Setup
    .\build-release.ps1 -SkipInstaller  # portable EXE + folder build only
    .\build-release.ps1 -NoClean        # faster rebuild (reuse PyInstaller cache)

The version comes from APP_VERSION in xboxDriveManager.py. Outputs:
    dist\Xbox Drive Manager.exe                       portable single-file EXE
    Xbox Drive Manager.exe                            (copy in project root)
    dist\XboxDriveManager-<version>-Folder\           folder build (fast startup)
    dist\XboxDriveManager-Setup-<version>.exe         Inno Setup (per-user, installs the folder build)
#>
param(
    [switch]$SkipInstaller,
    [switch]$NoClean
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location -LiteralPath $root

# --- Python ---------------------------------------------------------------
$py = $null
if ($env:XDM_PYTHON -and (Test-Path -LiteralPath $env:XDM_PYTHON)) {
    $py = $env:XDM_PYTHON
} else {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
    if (-not $py) {
        $candidate = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
        if (Test-Path -LiteralPath $candidate) { $py = $candidate }
    }
}
if (-not $py) { throw 'Python 3 was not found. Install Python or set XDM_PYTHON to python.exe.' }

function Invoke-PyInstaller([string[]]$PyArgs) {
    # PyInstaller logs to stderr; Windows PowerShell would turn that into a
    # terminating error under ErrorActionPreference=Stop, so relax it here.
    $eap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $py @PyArgs 2>&1 | ForEach-Object { Write-Host "$_" }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $eap
    if ($code -ne 0) { throw "PyInstaller failed (exit $code)" }
}

# --- Version from source ---------------------------------------------------
$source = Join-Path $root 'xboxDriveManager.py'
$src = Get-Content -LiteralPath $source -Raw -Encoding UTF8
if ($src -notmatch 'APP_VERSION\s*=\s*"([0-9]+(?:\.[0-9]+)*)"') {
    throw 'APP_VERSION not found in xboxDriveManager.py'
}
$ver = $Matches[1]
$parts = @($ver.Split('.') | ForEach-Object { [int]$_ })
while ($parts.Count -lt 4) { $parts += 0 }
$pv = @($ver.Split('.'))
while ($pv.Count -lt 3) { $pv += '0' }
$fvTuple = ($parts[0..3] -join ', ')
$fvDotted = ($parts[0..3] -join '.')
$productVer = ($pv[0..2] -join '.')
Write-Host "== Xbox Drive Manager v$ver ==" -ForegroundColor Cyan

# --- PyInstaller version resource -----------------------------------------
$tmp = Join-Path $env:TEMP 'opencode'
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
$viPath = Join-Path $tmp 'xdm_version_info.txt'
$vi = @"
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($fvTuple),
    prodvers=($fvTuple),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'Loopayeh'),
        StringStruct('FileDescription', 'Xbox Drive Manager'),
        StringStruct('FileVersion', '$fvDotted'),
        StringStruct('InternalName', 'XboxDriveManager'),
        StringStruct('LegalCopyright', 'Copyright (c) 2026 Loopayeh'),
        StringStruct('OriginalFilename', 'Xbox Drive Manager.exe'),
        StringStruct('ProductName', 'Xbox Drive Manager'),
        StringStruct('ProductVersion', '$productVer')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@
Set-Content -LiteralPath $viPath -Value $vi -Encoding UTF8
$diag = Join-Path $root 'diagnostics'
if (Test-Path -LiteralPath $diag) {
    Copy-Item -LiteralPath $viPath -Destination (Join-Path $diag 'xdm_version_info.txt') -Force
}

$dist = Join-Path $root 'dist'
New-Item -ItemType Directory -Path $dist -Force | Out-Null
$icon = Join-Path $root 'assets\logo.ico'
$assets = Join-Path $root 'assets'

function Get-BaseArgs([string]$Mode) {
    # Semi-closed source hardening: --optimize 2 strips docstrings/asserts from
    # the bundled bytecode (which PyInstaller keeps inside the PYZ archive, not
    # as loose .py files).  -s/--strip is intentionally not passed on Windows
    # (PyInstaller does not recommend it for PE files) and no --debug flags are
    # used, so no debug info or loose sources are added.
    $list = @(
        '-m', 'PyInstaller', '--noconfirm', $Mode, '--windowed', '--uac-admin',
        '--optimize', '2',
        '--name', 'Xbox Drive Manager',
        '--icon', $icon,
        '--version-file', $viPath,
        '--add-data', ($assets + ';assets')
    )
    if (-not $NoClean) { $list += '--clean' }
    return $list
}

function Assert-NoLoosePythonSources([string]$Folder) {
    # Guard: the shipped folder/installer payload must never contain readable
    # .py/.pyw source files alongside the compiled EXE.
    $loose = @(Get-ChildItem -LiteralPath $Folder -Recurse -File -Force | Where-Object {
        $_.Extension -ieq '.py' -or $_.Extension -ieq '.pyw'
    })
    if ($loose.Count -gt 0) {
        throw "Refusing to ship loose Python sources in ${Folder}: $($loose[0].FullName)"
    }
}

# --- 1) Portable single-file EXE ------------------------------------------
$oneArgs = Get-BaseArgs '--onefile'
$oneArgs += @('--distpath', $dist, '--workpath', (Join-Path $tmp 'xdm_build'),
              '--specpath', (Join-Path $tmp 'xdm_spec'), $source)
Invoke-PyInstaller $oneArgs
$builtExe = Join-Path $dist 'Xbox Drive Manager.exe'
$rootExe = Join-Path $root 'Xbox Drive Manager.exe'
Copy-Item -LiteralPath $builtExe -Destination $rootExe -Force
Write-Host "Portable EXE: $builtExe" -ForegroundColor Green

# --- 2) Folder build (fast startup; used by the Setup) --------------------
$stage = Join-Path $tmp 'xdm_onedir_stage'
$dirArgs = Get-BaseArgs '--onedir'
$dirArgs += @('--distpath', $stage, '--workpath', (Join-Path $tmp 'xdm_build_onedir'),
              '--specpath', (Join-Path $tmp 'xdm_spec_onedir'), $source)
Invoke-PyInstaller $dirArgs
$builtFolderSrc = Join-Path $stage 'Xbox Drive Manager'
if (-not (Test-Path -LiteralPath (Join-Path $builtFolderSrc 'Xbox Drive Manager.exe'))) {
    throw "Onedir build output not found: $builtFolderSrc"
}
$folderName = "XboxDriveManager-$ver-Folder"
$folder = Join-Path $dist $folderName
$distFull = [IO.Path]::GetFullPath($dist).TrimEnd('\')
$folderFull = [IO.Path]::GetFullPath($folder).TrimEnd('\')
if (-not $folderFull.StartsWith($distFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to replace folder outside dist: $folderFull"
}
if (Test-Path -LiteralPath $folderFull) {
    Remove-Item -LiteralPath $folderFull -Recurse -Force
}
Copy-Item -LiteralPath $builtFolderSrc -Destination $folderFull -Recurse -Force
Assert-NoLoosePythonSources $folderFull
$folderExe = Join-Path $folderFull 'Xbox Drive Manager.exe'
Write-Host "Folder build: $folderFull" -ForegroundColor Green

# --- 3) Build Setup (Inno Setup; installs the folder build) ----------------
$outputs = @($builtExe, $rootExe)
if (-not $SkipInstaller) {
    $iscc = Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'
    if (-not (Test-Path -LiteralPath $iscc)) {
        $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        if ($cmd) { $iscc = $cmd.Source }
    }
    if (-not $iscc -or -not (Test-Path -LiteralPath $iscc)) {
        throw 'Inno Setup 6 (ISCC.exe) was not found. Install it or rerun with -SkipInstaller.'
    }
    $eap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $iscc "/DAppVer=$ver" (Join-Path $root 'installer.iss') 2>&1 | ForEach-Object { Write-Host "$_" }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $eap
    if ($code -ne 0) { throw "Inno Setup failed (exit $code)" }
    $setup = Join-Path $dist "XboxDriveManager-Setup-$ver.exe"
    if (-not (Test-Path -LiteralPath $setup)) { throw "Setup output not found: $setup" }
    $outputs += $setup
    Write-Host "Setup: $setup" -ForegroundColor Green
}

Write-Host ''
Write-Host ("Folder build: {0}`n  exe {1:N0} bytes  SHA-256 {2}" -f $folderFull,
    (Get-Item -LiteralPath $folderExe).Length,
    (Get-FileHash -LiteralPath $folderExe -Algorithm SHA256).Hash)
foreach ($f in $outputs) {
    $item = Get-Item -LiteralPath $f
    $hash = (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash
    Write-Host ("{0}`n  {1:N0} bytes  SHA-256 {2}" -f $item.FullName, $item.Length, $hash)
}
