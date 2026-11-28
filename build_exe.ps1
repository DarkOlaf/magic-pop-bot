# Builds dist\MagicPopBot.exe (one file, no console window).
# Run from this folder:  .\build_exe.ps1
python -m pip install pyinstaller opencv-python numpy mss pyautogui keyboard pillow playwright pycaw psutil --quiet
python -m PyInstaller bot_gui.py --onefile --windowed --noconfirm --clean `
    --name MagicPopBot --icon icon.ico `
    --add-data "templates;templates" --add-data "icon.ico;." `
    --collect-all playwright
Write-Host "Built: $PSScriptRoot\dist\MagicPopBot.exe"
