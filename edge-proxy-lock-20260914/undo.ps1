$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'manage.py'
$pythonPath = (Get-Command pythonw.exe -ErrorAction Stop).Source
$process = Start-Process -FilePath $pythonPath -Verb RunAs -WindowStyle Hidden -ArgumentList ('"' + $scriptPath + '" undo') -PassThru
Write-Host ('Undo started. PID: ' + $process.Id)
Write-Host ('Result file: ' + (Join-Path $PSScriptRoot 'result-undo.json'))
