# Acceso directo "TALOS" (escritorio y menu Inicio) con su logo. Abre la app de TALOS: una sola ventana
# con los chats y la consola; TALOS arranca por dentro, sin ventana negra.
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$pyw = Join-Path $here 'venv\Scripts\pythonw.exe'
$app = Join-Path $here 'bot_ventana.py'
$ico = Join-Path $here 'talos.ico'
$sh = New-Object -ComObject WScript.Shell
$desk = [Environment]::GetFolderPath('Desktop')
Get-ChildItem -Path $desk -Filter *.lnk | ForEach-Object {
    $old = $sh.CreateShortcut($_.FullName)
    if ($old.TargetPath -like '*talos.bat' -and $_.Name -ne 'TALOS.lnk') {
        Remove-Item $_.FullName
        Write-Host "Quitado el acceso viejo: $($_.Name)"
    }
}
foreach ($dir in @($desk, [Environment]::GetFolderPath('Programs'))) {
    $l = $sh.CreateShortcut((Join-Path $dir 'TALOS.lnk'))
    $l.TargetPath = $pyw
    $l.Arguments = "`"$app`""
    $l.WorkingDirectory = $here
    $l.IconLocation = "$ico,0"
    $l.Description = 'TALOS - asistente de LAJT'
    $l.Save()
}
Start-Process ie4uinit.exe -ArgumentList '-show' -ErrorAction SilentlyContinue
Write-Host 'Listo: abre TALOS desde el escritorio o el menu Inicio.'
