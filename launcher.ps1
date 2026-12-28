$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$script = Join-Path $root 'xboxDriveManager.py'
if (-not (Test-Path -LiteralPath $script)) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show("xboxDriveManager.py was not found: $script", "Xbox Drive Manager") | Out-Null
    exit 1
}
$pyw = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\pythonw.exe'
if (-not (Test-Path -LiteralPath $pyw)) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $pyw = $cmd.Source }
}
if (-not $pyw -or -not (Test-Path -LiteralPath $pyw)) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show("pythonw.exe was not found. Install Python 3 or update the path in launcher.ps1.", "Xbox Drive Manager") | Out-Null
    exit 1
}
Start-Process -FilePath $pyw -ArgumentList ('"' + $script + '"') -WorkingDirectory $root -Verb RunAs
