@echo off
cd /d "%~dp0"

if not exist "log" mkdir "log"

:: ── ขั้นตอนที่ 1: ขอให้โปรแกรมออกอย่าง graceful ──────────────────────────
:: สร้าง stop.flag → โปรแกรมจะตรวจพบในรอบถัดไป flush ข้อมูลค้าง แล้วออก
echo. > "stop.flag"
echo [%date% %time%] STOP: Graceful stop requested >> "log\Stop_bot_log.txt"

:: รอให้โปรแกรม flush และออกเอง
:: โปรแกรมตรวจ flag ที่ต้นแต่ละรอบ → รอสูงสุด 1 รอบ (interval) + เวลา flush
:: ค่า default interval = 60 วินาที → รอ 75 วินาที (ปรับตาม Timing.interval ใน config.py)
echo Waiting for graceful shutdown (up to 75 seconds)...
timeout /t 75 /nobreak >nul

:: ── ขั้นตอนที่ 2: Force kill ถ้าโปรแกรมยังค้างอยู่ (safety net) ────────────
powershell -Command "Get-CimInstance Win32_Process -Filter \"Name = 'pythonw.exe'\" | Where-Object { $_.CommandLine -like '*main.py*' } | Invoke-CimMethod -MethodName Terminate" >nul 2>&1

echo [%date% %time%] STOP: Process terminated >> "log\Stop_bot_log.txt"
exit