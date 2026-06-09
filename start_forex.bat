@echo off
set PYTHONW=C:\Users\kewjr\AppData\Local\Programs\Python\Python313\pythonw.exe
set BOT=C:\Users\kewjr\BattureBot\forex_bot.py
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup

echo Killing any existing forex_bot process...
wmic process where "CommandLine like '%%forex_bot%%'" delete 2>nul
timeout /t 2 /nobreak >nul

echo Starting forex_bot.py silently...
start "" "%PYTHONW%" "%BOT%"

timeout /t 10 /nobreak >nul

echo Checking process...
tasklist /fi "IMAGENAME eq pythonw.exe" /fo table

echo.
echo Installing startup shortcut...
echo Set oWS = WScript.CreateObject("WScript.Shell") > "%TEMP%\mk_forex_shortcut.vbs"
echo sLinkFile = "%STARTUP%\BattureBot-Forex.lnk" >> "%TEMP%\mk_forex_shortcut.vbs"
echo Set oLink = oWS.CreateShortcut(sLinkFile) >> "%TEMP%\mk_forex_shortcut.vbs"
echo oLink.TargetPath = "%PYTHONW%" >> "%TEMP%\mk_forex_shortcut.vbs"
echo oLink.Arguments = """%BOT%""" >> "%TEMP%\mk_forex_shortcut.vbs"
echo oLink.WorkingDirectory = "C:\Users\kewjr\BattureBot" >> "%TEMP%\mk_forex_shortcut.vbs"
echo oLink.WindowStyle = 7 >> "%TEMP%\mk_forex_shortcut.vbs"
echo oLink.Save >> "%TEMP%\mk_forex_shortcut.vbs"
cscript //nologo "%TEMP%\mk_forex_shortcut.vbs"

echo.
echo Done. Tailing forex_bot.log...
timeout /t 5 /nobreak >nul
type "C:\Users\kewjr\BattureBot\logs\forex_bot.log" 2>nul | more +1
