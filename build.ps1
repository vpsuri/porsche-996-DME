$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Create .venv and install .[build] first. See README.md.'
}
Push-Location $root
try {
    & $python -m PyInstaller --clean --noconfirm --onefile --windowed `
        --name '996 Diagnostic Studio' --paths (Join-Path $root 'src') `
        --add-data "$(Join-Path $root 'src/diagnostic_studio/resources'):diagnostic_studio/resources" `
        --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets `
        --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick `
        --distpath (Join-Path $root 'dist') --workpath (Join-Path $root 'build') `
        --specpath (Join-Path $root 'build') (Join-Path $root 'desktop.py')
    if ($LASTEXITCODE -ne 0) { throw 'Desktop build failed.' }
}
finally {
    Pop-Location
}
