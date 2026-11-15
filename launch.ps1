$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$miniPython = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $miniPython)) {
    throw 'Create the Python 3.11 virtual environment first. See README.md.'
}
Start-Process -FilePath $miniPython -ArgumentList '-B','-m','mini_hq' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
