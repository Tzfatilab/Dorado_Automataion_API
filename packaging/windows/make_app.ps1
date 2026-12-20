# Create desktop and Start-menu shortcuts after installing the GUI.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/make_app.ps1
[CmdletBinding()]
param(
    [string]$DesktopDirectory = [Environment]::GetFolderPath('Desktop'),
    [string]$StartMenuDirectory = [Environment]::GetFolderPath('Programs'),
    [string]$LauncherDirectory = (Join-Path $env:LOCALAPPDATA 'Telomere Analyzer')
)
$ErrorActionPreference = 'Stop'
$repoDirectory = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$guiPython = Join-Path $repoDirectory '.venv/Scripts/pythonw.exe'
$icon = Join-Path $PSScriptRoot 'AppIcon.ico'
if (-not (Test-Path -LiteralPath $guiPython -PathType Leaf)) {
    throw "Not found: $guiPython. Install the GUI first (INSTALL.md, step 2)."
}
if (-not (Test-Path -LiteralPath $icon -PathType Leaf)) {
    throw "Missing icon: $icon"
}
New-Item -ItemType Directory -Path $LauncherDirectory -Force | Out-Null
# Escape apostrophes in generated PowerShell literals containing user paths.
function Quote-Literal([string]$Value) { return "'" + $Value.Replace("'", "''") + "'" }
$launcher = Join-Path $LauncherDirectory 'launch.ps1'
$content = @(
    '$ErrorActionPreference = ''Stop'''
    ('$env:PATH = ' + (Quote-Literal $env:PATH))
    ('$guiPython = ' + (Quote-Literal $guiPython))
    'if (-not (Test-Path -LiteralPath $guiPython)) {'
    '    Add-Type -AssemblyName System.Windows.Forms'
    '    [System.Windows.Forms.MessageBox]::Show("Reinstall the GUI and rerun packaging/windows/make_app.ps1.", "Telomere Analyzer not found") | Out-Null'
    '    exit 1'
    '}'
    ('Start-Process -FilePath $guiPython -ArgumentList ''-m'', ''dorado_gui.main'' -WorkingDirectory ' + (Quote-Literal $repoDirectory))
)
Set-Content -LiteralPath $launcher -Value $content -Encoding UTF8
$shortcutShell = New-Object -ComObject WScript.Shell
foreach ($directory in @($DesktopDirectory, $StartMenuDirectory)) {
    if ([string]::IsNullOrWhiteSpace($directory)) { continue }
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    $shortcutPath = Join-Path $directory 'Telomere Analyzer.lnk'
    $shortcut = $shortcutShell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = Join-Path $PSHOME 'powershell.exe'
    $shortcut.Arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $launcher + '"'
    $shortcut.WorkingDirectory = $repoDirectory
    $shortcut.IconLocation = $icon + ',0'
    $shortcut.Description = 'Telomere Analyzer'
    $shortcut.WindowStyle = 7
    $shortcut.Save()
    Write-Output "Created: $shortcutPath"
}
Write-Output 'Rerun this script if you move the project or change the analysis-tool PATH.'
