$Host.UI.RawUI.WindowTitle = "RMRP Discord Bot"

Set-Location $PSScriptRoot

while ($true) {
    Write-Host "Запуск бота..." -ForegroundColor Green

    python main.py

    Write-Host "Бот остановился. Перезапуск через 5 секунд..." -ForegroundColor Yellow
    Start-Sleep -Seconds 5
}