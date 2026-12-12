param(
    [string]$Part = "m48pa",
    [string]$BitClock = "10"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$outDir = Join-Path $root "dumps"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

# avrdude 8.x (winget: AVRDudes.AVRDUDE) — корректно работает с USBasp на Win11.
$avrdude = (Get-Command avrdude -ErrorAction SilentlyContinue).Source
if (-not $avrdude) {
    $avrdude = (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter avrdude.exe -ErrorAction SilentlyContinue |
                Select-Object -First 1).FullName
}
if (-not $avrdude) { throw "avrdude не найден. Установите: winget install AVRDudes.AVRDUDE" }

$flash = Join-Path $outDir "stock_flash.bin"
$eeprom = Join-Path $outDir "stock_eeprom.bin"

Write-Host "avrdude: $avrdude" -ForegroundColor DarkGray
Write-Host "== signature ==" -ForegroundColor Cyan
& $avrdude -c usbasp -p $Part -B $BitClock -U "signature:r:-:h"

Write-Host "== fuses / lock ==" -ForegroundColor Cyan
& $avrdude -c usbasp -p $Part -B $BitClock `
    -U "lfuse:r:-:h" -U "hfuse:r:-:h" -U "efuse:r:-:h" -U "lock:r:-:h"

Write-Host "== flash -> $flash ==" -ForegroundColor Cyan
& $avrdude -c usbasp -p $Part -B $BitClock -U "flash:r:$flash`:r"

Write-Host "== eeprom -> $eeprom ==" -ForegroundColor Cyan
& $avrdude -c usbasp -p $Part -B $BitClock -U "eeprom:r:$eeprom`:r"

Write-Host "Готово. Дампы в $outDir" -ForegroundColor Green
