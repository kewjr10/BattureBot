@echo off
set DEST=C:\Users\kewjr\OneDrive\Documents\Rainmeter\Skins\BattureBot
set PYTHONW=C:\Users\kewjr\AppData\Local\Programs\Python\Python313\pythonw.exe
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup

echo Copying skin files...
mkdir "%DEST%" 2>nul
copy /Y "%~dp0dashboard\BattureBot.ini" "%DEST%\"
copy /Y "%~dp0dashboard\fetch_dashboard_data.py" "%DEST%\"
copy /Y "%~dp0dashboard\widget_daemon.py" "%DEST%\"

echo Seeding initial data...
"%PYTHONW%" "%DEST%\fetch_dashboard_data.py"

echo Killing any existing daemon...
taskkill /f /fi "WINDOWTITLE eq widget_daemon*" 2>nul
wmic process where "CommandLine like '%%widget_daemon%%'" delete 2>nul

echo Installing startup shortcut (no admin needed)...
echo Set oWS = WScript.CreateObject("WScript.Shell") > "%TEMP%\mk_shortcut.vbs"
echo sLinkFile = "%STARTUP%\BattureBot-Widget.lnk" >> "%TEMP%\mk_shortcut.vbs"
echo Set oLink = oWS.CreateShortcut(sLinkFile) >> "%TEMP%\mk_shortcut.vbs"
echo oLink.TargetPath = "%PYTHONW%" >> "%TEMP%\mk_shortcut.vbs"
echo oLink.Arguments = """%DEST%\widget_daemon.py""" >> "%TEMP%\mk_shortcut.vbs"
echo oLink.WorkingDirectory = "%DEST%" >> "%TEMP%\mk_shortcut.vbs"
echo oLink.WindowStyle = 7 >> "%TEMP%\mk_shortcut.vbs"
echo oLink.Save >> "%TEMP%\mk_shortcut.vbs"
cscript //nologo "%TEMP%\mk_shortcut.vbs"
echo Startup shortcut installed.

echo Starting daemon now (no window)...
start "" "%PYTHONW%" "%DEST%\widget_daemon.py"

echo.
echo Done. Daemon running, updates every 5 seconds. Reload BattureBot.ini in Rainmeter.
pause
