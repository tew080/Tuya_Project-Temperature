@echo off
cd /d "%~dp0"

:: สร้างโฟลเดอร์ log หากยังไม่มี
if not exist "log" mkdir "log"

:: ปิดเฉพาะบอท main.py ตัวเก่าที่อาจค้างอยู่ (ไม่กระทบโปรเซสอื่น)
powershell -Command "Get-CimInstance Win32_Process -Filter \"Name = 'pythonw.exe'\" | Where-Object { $_.CommandLine -like '*main.py*' } | Invoke-CimMethod -MethodName Terminate" >nul 2>&1

:: ลบ stop.flag ที่อาจค้างจากการรันครั้งก่อน
if exist "stop.flag" del /f /q "stop.flag"

:: บันทึกวันเวลาที่สั่ง Start
echo [%date% %time%] START: Bot started >> "log\Start_bot_log.txt"

:: เริ่มรันบอทใหม่เบื้องหลัง
:: หมายเหตุ: stdout และ stderr ถูกจัดการโดย Python เอง → log\monitor.log
::           (rotating 10 MB x 5 files) ไม่ต้อง redirect ที่นี่อีกต่อไป
start "" /b "C:\Python315\pythonw.exe" "main.py"
exit