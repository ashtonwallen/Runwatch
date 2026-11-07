# Start Runwatch with Windows. Remove the shortcut from shell:startup to undo.
$root = $PSScriptRoot
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut("$([Environment]::GetFolderPath('Startup'))\Runwatch.lnk")
$lnk.TargetPath = "$root\.venv\Scripts\pythonw.exe"
$lnk.Arguments = '-m runwatch tray'
$lnk.WorkingDirectory = $root
$lnk.Save()
Write-Host "Runwatch will start at login."
