# Tuya T307 Monitor → LINE / Telegram

โปรแกรมอ่านค่าอุณหภูมิ/ความชื้นจากเซ็นเซอร์ Tuya T307 ผ่าน Tuya Cloud
แล้วส่ง **แจ้งเตือนใหม่ แจ้งเตือนซ้ำขณะยังผิดปกติ แจ้งกลับสู่ปกติ และรายงานสถานะตามรอบ**
เข้ากลุ่ม LINE (Flex Message) และ/หรือแชท Telegram (เนื้อหาและรูปแบบเดียวกัน)
พร้อมบันทึกค่าที่อ่านได้ (วันที่/เวลา, สถานที่, ค่าที่วัดได้, สถานะ) ลง Google Sheets โดยหากใช้ Apps Script ชีตจะมี `Report` เหตุการณ์ผิดปกติรายวัน และ `Summary` (รายวัน/สัปดาห์/เดือน) เพิ่มให้ด้วย
ทุกรายการจะเขียนลงคิว SQLite ในเครื่องก่อน จึงไม่สูญหายแม้ Google ใช้งานไม่ได้
การแจ้งเตือนใน Telegram กรณีอุณหภูมิผิดปกติและอุปกรณ์ออฟไลน์มี **ปุ่มคู่มือ** (หน้าข้อควรปฏิบัติที่โฮสต์บน Telegraph)
รองรับสูงสุด 10 อุปกรณ์ โดยแต่ละตัวมีสถานะแจ้งเตือนแยกกัน และตั้งค่าเกณฑ์แยกรายอุปกรณ์ได้

🇬🇧 English version: [README.md](README.md)

## โครงสร้างโปรเจกต์

```
tuya_monitor/
├── main.py                  # จุดเริ่มต้น (python main.py) และตั้งค่าการเขียน log ไปที่ log/monitor.log
├── requirements.txt         # requests, python-dotenv, tuya-connector-python
├── .env                     # ค่าตั้งและความลับของคุณ (ไม่ขึ้น git, สร้างเอง)
├── .gitignore
├── apps_script/
│   ├── scrip.gs             # Google Apps Script source (paste into the Sheet's Apps Script editor)
│   └── appsscript.json      # Apps Script manifest (time zone)
├── StartMonitor.bat         # Windows: start the monitor
├── StopMonitor.bat          # Windows: stop the monitor (graceful, via stop.flag)
├── stop.flag                # Temporary: created by StopMonitor.bat, removed by the program
├── log/                     # Created automatically
│   ├── monitor.log          # log ของโปรแกรม (หมุนเวียนไฟล์ 10 MB x 5 ไฟล์, เก็บเฉพาะบรรทัดสำคัญ)
│   ├── Start_bot_log.txt    # บรรทัด START ที่ StartMonitor.bat บันทึก
│   └── Stop_bot_log.txt     # บรรทัด STOP ที่ StopMonitor.bat บันทึก
├── data/                    # สร้างอัตโนมัติ
│   ├── spool.db             # คิวข้อมูลถาวรในเครื่อง (readings/events) ทนต่อ crash
│   ├── spool.db-wal         # ไฟล์ write-ahead log ของ spool.db (โหมด WAL เป็นเรื่องปกติ)
│   ├── spool.db-shm         # ไฟล์ดัชนีหน่วยความจำร่วมของ spool.db (เป็นเรื่องปกติ)
│   ├── state.json           # สถานะแจ้งเตือน สถานะออนไลน์ เวลาเริ่มต้น และรอบรายงานล่าสุด (ทนต่อการรีสตาร์ต สูงสุด 72 ชม.)
│   ├── telegraph.json       # Telegraph access token + URL/hash ของหน้าคู่มือ (ปุ่ม Telegram; ไม่ควรขึ้น git)
│   └── monitor.lock         # ล็อกไม่ให้รันหลาย instance พร้อมกัน
├── README.md
├── README.th.md
└── app/
    ├── __init__.py
    ├── config.py            # โหลด/ตรวจ .env, ค่าเกณฑ์, ช่วงเวลา, รายการอุปกรณ์
    ├── monitor.py           # ลูปอ่านค่าเซ็นเซอร์ (run)
    ├── models.py            # Device, Reading, DeviceSnapshot, DeviceState
    ├── tuya_client.py       # เชื่อมต่อ Tuya Cloud, read_device / read_sensor, เชื่อมต่อใหม่อัตโนมัติ
    ├── line_notifier.py     # สร้าง Flex Message + ส่ง LINE push (และเก็บข้อความที่ใช้ร่วมกัน)
    ├── telegram_notifier.py # สร้างข้อความเนื้อหาเดียวกันเป็น HTML + ส่ง Telegram sendMessage + ปุ่มคู่มือ (เธรดรับการกดปุ่มเบื้องหลัง)
    ├── guide_pages.py       # หน้าข้อควรปฏิบัติบน Telegraph (ปลายทางของปุ่มใน Telegram)
    ├── notifier.py          # Notifier interface + MultiNotifier (ส่งทุกช่องทาง + ลองส่งซ้ำแบบ delayed)
    ├── alerts.py            # ตรรกะแจ้งเตือน / แจ้งซ้ำ / กลับสู่ปกติ / offline / อ่านไม่ได้ + รายงานสถานะ
    ├── data_logger.py       # คิว SQLite ในเครื่อง, จำกัดความถี่, retry, ชุดข้อมูลแบบไม่ซ้ำ
    ├── apps_script_logger.py # แบบ A: Apps Script Web App
    ├── sheets_logger.py     # แบบ B: Sheets API + service account
    ├── state_store.py       # บันทึกสถานะแจ้งเตือนข้ามการรีสตาร์ต
    ├── health.py            # Heartbeat ภายนอก (dead-man's switch)
    ├── singleton.py         # ป้องกันการรันซ้ำ
    └── export_spool.py      # ส่งออก spool.db → CSV
```

ใช้เฉพาะการบันทึกด้วย service account (วิธี B, ไม่บังคับ) และ **ยังไม่มีในโฟลเดอร์ปัจจุบัน**: สร้าง `credentials/service_account.json` (ไม่ขึ้น git) เมื่อเลือกใช้วิธีนั้น

ลำดับการทำงาน: `main.py` → `config.load_settings()` → `monitor.run()` →
`TuyaClient.read_device()` → `alerts.process_device()` → `MultiNotifier.send_flex()` →
`LineNotifier` / `TelegramNotifier` ส่วนค่าที่อ่านและเหตุการณ์จะส่งเข้า data logger (เขียนลง spool ในเครื่องก่อน) ซึ่งถูก flush หนึ่งครั้งต่อรอบ

แต่ละรอบ: อ่านทุกอุปกรณ์ → `process_read_ok` / `process_read_failure` → `process_device` → `send_connectivity` → `logger.flush()` → `notifier.retry_pending()` → `store.save()` → ping heartbeat และ `monitor.run()` ยังเริ่มเธรดรับการกดปุ่มของ Telegram (`TelegramNotifier.start()`) ด้วย

## การติดตั้งและรัน

แนะนำ Python 3.10 ขึ้นไป

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt  # requests>=2.31, python-dotenv>=1.0, tuya-connector-python>=0.1.2
# สร้างไฟล์ .env ที่โฟลเดอร์หลัก (ดูตารางในหัวข้อการตั้งค่า (.env) ด้านล่าง)
python main.py
```

หยุดโปรแกรมด้วย `Ctrl+C` (ระบบจะพยายามส่งข้อมูลบันทึกที่ค้างอยู่อีกครั้งก่อนปิด) `log/`, `data/` และ `stop.flag` อ้างอิงจากโฟลเดอร์ของโปรเจกต์ (ไม่ใช่โฟลเดอร์ที่สั่งรัน) จึงรัน `main.py` จากที่ใดก็ได้ แต่คำสั่งอื่น เช่น `python -m app.export_spool` ควรรันจากโฟลเดอร์หลัก

บน Windows ใช้ `StartMonitor.bat` / `StopMonitor.bat` เพื่อรันเบื้องหลังได้ (ดูหัวข้อ *สคริปต์ Windows และไฟล์ log* ด้านล่าง)

โปรแกรมอ่าน `.env` จากโฟลเดอร์หลักของโปรเจกต์ก่อน แล้วจึงอ่านจากตำแหน่งค้นหาเริ่มต้น (ค่าที่ตั้งไว้แล้วจะไม่ถูกเขียนทับ)

## สคริปต์ Windows และไฟล์ log

| ไฟล์ | ทำอะไร |
|---|---|
| `StartMonitor.bat` | สร้าง `log/` หากยังไม่มี, ปิด `main.py` ตัวเก่าที่ค้างอยู่แบบบังคับ (เฉพาะโปรเซส `pythonw.exe` ที่รัน `main.py`), ลบ `stop.flag` ที่ค้าง, เพิ่มบรรทัด `START` ใน `log/Start_bot_log.txt` แล้วเริ่ม `main.py` เบื้องหลังด้วย `pythonw.exe` |
| `StopMonitor.bat` | เพิ่มบรรทัด `STOP` ใน `log/Stop_bot_log.txt`, สร้าง `stop.flag`, รอ 75 วินาที แล้วบังคับปิด `main.py` ที่ยังเหลืออยู่ |

- **หยุดแบบ graceful**: โปรแกรมตรวจ `stop.flag` ที่ต้นทุกรอบ และทุก 1 วินาทีระหว่างรอรอบอ่านถัดไป (รวมถึงขณะยังพยายามเชื่อมต่อ Tuya ครั้งแรก) จึงรับรู้การหยุดภายในประมาณ 1 วินาที เมื่อพบจะลบไฟล์ ออกจากลูป หยุดเธรดรับปุ่ม Telegram, flush ข้อมูลบันทึกที่ค้าง, บันทึก `data/state.json` แล้วจึงปิด รอบอ่านที่กำลังทำงานอยู่จะทำให้เสร็จก่อน (คำขอ Tuya หนึ่งครั้งอาจรอได้ถึง 30 วินาทีก่อน timeout) การรอ 75 วินาทีจึงเป็นเวลาเผื่อ ไม่ขึ้นกับ `POLL_INTERVAL` การบังคับปิด (รวมถึงที่ `StartMonitor.bat` ทำกับตัวเก่า) จะไม่ flush ข้อมูลที่พักอยู่อาจหาย
- **Path ของ Python**: `StartMonitor.bat` เรียก `C:\Python315\pythonw.exe` — แก้เป็น `pythonw.exe` ของเครื่องคุณ สคริปต์ใช้ Python ตัวนั้น ไม่ใช่ `.venv` จึงต้องติดตั้งไลบรารีไว้ในตัวนั้น (หรือแก้ path เป็น `.venv\Scripts\pythonw.exe`)
- **ไม่มี console**: `pythonw.exe` ไม่มีหน้าต่าง console ดังนั้น `main.py` จะเปลี่ยนเส้นทาง `print()` และ error ไปที่ `log/monitor.log` เมื่อรันจาก terminal ผลลัพธ์จะแสดงที่ console (ไม่กรอง) และเขียนลงไฟล์ log ด้วย

### `log/monitor.log`

ไฟล์หมุนเวียน (10 MB x 5 ไฟล์) ตั้งใจเก็บเฉพาะบรรทัดสำคัญ:

- **เก็บ**: การเริ่มต้น/เชื่อมต่อสำเร็จ (`Connected successfully!`, `Multi-device monitoring started`, `Alarm state restored …`, `Google Sheets connected`, `Apps Script connected`), การกลับมาใช้งานได้ (`… recovered`, `… readable again`, `… available again`, `Heartbeat recovered`, `Tuya reconnected successfully!`), warning ทั้งหมด และบรรทัดที่รายงานปัญหา (error, failed, unavailable, unable, invalid, incomplete, missing, not found, timeout, `No devices readable`, `retry in`, `dropping`, `spool`, `Another monitor instance`, …)
- **ไม่เขียน**: บรรทัดค่าที่อ่านตามรอบ, การยืนยันการส่งแจ้งเตือน / `[RECOVERED]` / `STATUS REPORT` (`… notification sent: …`) และบรรทัดยืนยันออฟไลน์
- **รหัสออกจากโปรแกรม** (เห็นเมื่อรันจาก terminal): `1` = ตั้งค่าผิดพลาด, `2` = มี instance อื่นรันอยู่แล้ว

## การตั้งค่า (.env)

ตัวแปรทั้งหมดอยู่ในไฟล์ `.env` ที่โฟลเดอร์หลัก ตารางด้านล่างรวมทุกตัวแปร

### ค่าที่จำเป็นและช่องทางแจ้งเตือน

| ตัวแปร | จำเป็น | คำอธิบาย |
|---|---|---|
| `TUYA_ACCESS_ID` | ✅ | Access ID จาก Tuya IoT Platform |
| `TUYA_ACCESS_SECRET` | ✅ | Access Secret จาก Tuya IoT Platform |
| `TUYA_API_ENDPOINT` | ✅ | เช่น `https://openapi.tuyaus.com` (เลือกตาม data center ของโปรเจกต์) |
| `LINE_CHANNEL_ACCESS_TOKEN` | ⚠️ | Channel Access Token ของ LINE Bot (ตั้งคู่กับ `LINE_GROUP_ID`) |
| `LINE_GROUP_ID` | ⚠️ | Group ID ของกลุ่ม LINE ปลายทาง |
| `TELEGRAM_BOT_TOKEN` | ⚠️ | Bot token จาก @BotFather (ตั้งคู่กับ `TELEGRAM_CHAT_ID`) |
| `TELEGRAM_CHAT_ID` | ⚠️ | ID ของแชท/กลุ่ม/ช่องปลายทาง (กลุ่มเป็นเลขติดลบ เช่น `-1001234567890`) หรือ `@channelname` |
| `TELEGRAM_MESSAGE_THREAD_ID` | – | ไม่บังคับ: ID ของหัวข้อ (Topic, เลขจำนวนเต็มบวก) เมื่อปลายทางเป็นกลุ่มแบบ Forum |

⚠️ ต้องตั้งค่าอย่างน้อย 1 ช่องทางให้ครบ (LINE และ/หรือ Telegram) เปิดพร้อมกันได้ ถ้าตั้งค่าช่องทางใดไม่ครบคู่จะเกิด error

**ตั้งค่า Telegram:** สร้างบอทด้วย @BotFather เพิ่มบอทเข้ากลุ่ม (และอนุญาตให้ส่งข้อความ) พิมพ์ข้อความอะไรก็ได้ในกลุ่ม แล้วเปิด `https://api.telegram.org/bot<TOKEN>/getUpdates` เพื่ออ่านค่า `chat.id`

ปุ่มคู่มือของ Telegram ไม่ต้องตั้งค่าเพิ่ม (ดูหัวข้อ *ปุ่มคู่มือใน Telegram*) แต่บอทต้องไม่ตั้ง webhook ไว้ เพราะตัวรับการกดปุ่มใช้ `getUpdates` แบบ long polling

### อุปกรณ์ (สูงสุด 10 ตัว)

| ตัวแปร | จำเป็น | คำอธิบาย |
|---|---|---|
| `TUYA_DEVICE_ID_1` … `_10` | อย่างน้อย 1 ตัว | Device ID ของอุปกรณ์ (ใช้ `TUYA_DEVICE_ID` แบบเดิมสำหรับตัวที่ 1 ได้) |
| `TUYA_DEVICE_NAME_1` … `_10` | ไม่บังคับ | ชื่อที่แสดง / สถานที่ ตัวที่ 1 รองรับ `TUYA_DEVICE_NAME` / `LOCATION_NAME` ด้วย ค่าเริ่มต้น: `T307 Device N` |
| `TUYA_TEMP_MIN_1` … `_10` | ไม่บังคับ | อุณหภูมิต่ำสุดเฉพาะอุปกรณ์ (°C) |
| `TUYA_TEMP_MAX_1` … `_10` | ไม่บังคับ | อุณหภูมิสูงสุดเฉพาะอุปกรณ์ (°C) |
| `TUYA_HUM_LIMIT_1` … `_10` | ไม่บังคับ | ความชื้นสูงสุดเฉพาะอุปกรณ์ (%, 0–100) |

ค่าเกณฑ์รายอุปกรณ์ไม่บังคับและตั้งแยกกันได้ ตัวแปรที่ไม่ได้ตั้งจะใช้ค่าส่วนกลาง (`TUYA_TEMP_MIN` / `TUYA_TEMP_MAX` / `TUYA_HUM_LIMIT` หรือค่าเริ่มต้นในโค้ด) ค่าต้องเป็นตัวเลขจำกัด และเมื่อมีการตั้งค่าแทนที่ตัวใดตัวหนึ่ง `TUYA_TEMP_MIN_n` ต้องต่ำกว่า `TUYA_TEMP_MAX_n` (ตรวจหลังรวมกับค่าเริ่มต้นแล้ว) เลข `n` ตรงกับ `TUYA_DEVICE_ID_n`

หากมี Device ID ซ้ำ โปรแกรมจะหยุดพร้อมข้อผิดพลาดตั้งแต่เริ่มต้น ส่วน Device ID ที่ว่างจะถูกข้าม

### เกณฑ์และช่วงเวลาส่วนกลาง (ไม่บังคับ)

ค่าเริ่มต้นอยู่ใน `app/config.py` ตัวแปรด้านล่างจะแทนที่ค่าเหล่านั้น หากค่าไม่ถูกต้อง โปรแกรมจะหยุดตั้งแต่เริ่มพร้อม `Configuration error`

| ตัวแปร | ค่าเริ่มต้น | คำอธิบาย |
|---|---|---|
| `TUYA_TEMP_MIN` | `2.0` | อุณหภูมิต่ำสุด (°C) ของอุปกรณ์ที่ไม่ได้ตั้ง `TUYA_TEMP_MIN_n` เอง |
| `TUYA_TEMP_MAX` | `8.0` | อุณหภูมิสูงสุด (°C) ต้องสูงกว่า `TUYA_TEMP_MIN` |
| `TUYA_HUM_LIMIT` | `80.0` | ความชื้นสูงสุด (%, 0–100) |
| `POLL_INTERVAL` | `60` | วินาทีระหว่างการอ่านค่าเซ็นเซอร์ (จำนวนเต็ม > 0) |
| `ALERT_REPEAT_INTERVAL` | `300` | วินาทีระหว่างการแจ้งซ้ำ `[ONGOING]` ขณะอุปกรณ์ยังผิดปกติ |
| `REPORT_INTERVAL` | `21600` | วินาทีระหว่าง `STATUS REPORT` (ใช้เมื่อไม่ได้ตั้ง `REPORT_TIMES`) |
| `OFFLINE_CONFIRM_POLLS` | `2` | จำนวนรอบที่ออฟไลน์ติดกันก่อนยืนยันว่าอุปกรณ์ออฟไลน์ |
| `OFFLINE_ALERT_AFTER` | `900` | วินาทีที่ออฟไลน์ติดต่อกันก่อนส่งแจ้งเตือน DEVICE OFFLINE จริง (0 = ไม่ส่งเลย) |
| `READ_FAIL_ALERT_POLLS` | `5` | จำนวนรอบที่อ่านจาก Tuya Cloud ไม่สำเร็จติดต่อกันก่อนส่ง CANNOT READ DEVICE |
| `ALERT_CONFIRM_POLLS` | `1` | จำนวนรอบที่ค่าผิดปกติติดต่อกันก่อนส่งแจ้งเตือนครั้งแรก |
| `REPORT_TIMES` | – (ว่าง) | เวลาส่ง `STATUS REPORT` ที่กำหนดเป็นนาฬิกา รูปแบบ `HH:MM` คั่นด้วยจุลภาค เช่น `08:00,14:00,20:00` เมื่อตั้งแล้วจะใช้แทน `REPORT_INTERVAL` |
| `REPORT_CATCHUP` | `1800` | เมื่อใช้ `REPORT_TIMES`: ยังส่งรอบนั้นได้ช้ากว่ากำหนดไม่เกินกี่วินาที (เช่น หลังรีสตาร์ต) เกินแล้วข้ามไปรอบถัดไป ต้อง ≥ `POLL_INTERVAL` |
| `REPORT_ALL` | `0` | `0` = ส่งรายงานเฉพาะอุปกรณ์ที่ค่าอยู่ในเกณฑ์, `1` = ส่งทุกอุปกรณ์ รวมถึงที่ผิดปกติและออฟไลน์ |

```
TUYA_TEMP_MIN=2
TUYA_TEMP_MAX=8
TUYA_HUM_LIMIT=80
POLL_INTERVAL=60
ALERT_REPEAT_INTERVAL=300
REPORT_INTERVAL=21600
OFFLINE_CONFIRM_POLLS=2
OFFLINE_ALERT_AFTER=900
READ_FAIL_ALERT_POLLS=5
ALERT_CONFIRM_POLLS=1
# REPORT_TIMES=08:00,14:00,20:00   (ไม่บังคับ: เวลาส่งรายงานแบบกำหนดเอง ใช้แทน REPORT_INTERVAL)
# REPORT_CATCHUP=1800
# REPORT_ALL=0
```

ค่าเกณฑ์ รวมถึง `LOG_INTERVAL`, `ALERT_REPEAT_INTERVAL` และเวลาออฟไลน์ (`POLL_INTERVAL` × `OFFLINE_CONFIRM_POLLS`) ถูกส่งไปที่ Apps Script ตอนเริ่มโปรแกรมด้วย (แสดงในบล็อกคำอธิบาย) `POLL_INTERVAL` ไม่มีผลต่อความเร็วในการหยุดโปรแกรม เพราะตรวจ stop flag ทุกวินาที

### Heartbeat (ไม่บังคับ)

| ตัวแปร | ค่าเริ่มต้น | คำอธิบาย |
|---|---|---|
| `HEARTBEAT_URL` | – | URL ของบริการภายนอก เช่น healthchecks.io หรือ Uptime Kuma (Push) ต้องขึ้นต้นด้วย `https://` หรือ `http://` |
| `HEARTBEAT_INTERVAL` | `300` | วินาทีระหว่างการ ping ที่สำเร็จ |

ถ้าโปรแกรมหยุดทำงานทั้งระบบ (เครื่องดับ, crash, ค้าง, ไม่มีเน็ต) การ ping จะหยุด → บริการภายนอกจะแจ้งเตือนแทน

การ ping (HTTP GET, สถานะต่ำกว่า 400 ถือว่าสำเร็จ) จะส่งเฉพาะหลังรอบที่อ่านอุปกรณ์ได้อย่างน้อย 1 ตัว และไม่ถี่กว่า `HEARTBEAT_INTERVAL` ระบบจะแสดงข้อความเมื่อ ping ล้มเหลวและเมื่อกลับมาปกติ โดยซ่อน URL ในข้อความ error

### การบันทึกลง Google Sheets (ไม่บังคับ)

| ตัวแปร | จำเป็น | คำอธิบาย |
|---|---|---|
| `GOOGLE_APPS_SCRIPT_URL` | ไม่บังคับ | Apps Script Web App URL (วิธี A) ต้องขึ้นต้นด้วย `https://script.google.com/` ใส่แล้วเปิดการบันทึก |
| `GOOGLE_APPS_SCRIPT_TOKEN` | ต้องใส่คู่กับ URL | ต้องตรงกับ Script property `API_TOKEN` |
| `GOOGLE_SHEET_ID` | ไม่บังคับ | วิธี B: Spreadsheet ID หรือ URL เต็ม |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | ไม่บังคับ | วิธี B: path ของไฟล์ JSON (ค่าเริ่มต้น `credentials/service_account.json` path แบบสัมพัทธ์อ้างอิงจากโฟลเดอร์หลักของโปรเจกต์ และไฟล์ต้องมีอยู่จริง) |
| `LOG_INTERVAL` | ไม่บังคับ | ความถี่บันทึกค่าปกติต่ออุปกรณ์ (วินาที, ค่าเริ่มต้น `300`, ต้องเป็นจำนวนเต็มมากกว่า 0) |

หากไม่ตั้งค่าทั้งวิธี A และ B การบันทึกจะถูกปิด แต่โปรแกรมยังทำงานตามปกติ

## การบันทึกข้อมูลลง Google Sheets

มี 2 วิธีเขียนลงชีต เลือกอย่างใดอย่างหนึ่ง หากตั้งค่าทั้งคู่ ระบบจะใช้ Apps Script

### วิธี A — Apps Script (แนะนำ ไม่ต้องใช้ service account)

1. สร้าง Google Sheet → **Extensions → Apps Script**
2. แทนที่โค้ดในตัวแก้ไขด้วย `scrip.gs` (ไม่บังคับ: เปิด *Project Settings → Show "appsscript.json"* แล้ววาง `appsscript.json` และตั้ง time zone ของคุณ)
3. **Project Settings → Script properties → Add**: `API_TOKEN` = รหัสลับแบบสุ่มยาว ๆ เช่น `python -c "import secrets; print(secrets.token_urlsafe(32))"`
4. **Deploy → New deployment → Web app**: *Execute as* **Me**, *Who has access* **Anyone** → อนุญาตสิทธิ์ → คัดลอก Web app URL (`.../exec`)
5. ใน `.env` ตั้ง `GOOGLE_APPS_SCRIPT_URL=<url>` และ `GOOGLE_APPS_SCRIPT_TOKEN=<รหัสลับเดียวกัน>`
6. ตั้ง time zone ของสเปรดชีต (**File → Settings** เช่น `Asia/Bangkok`) ให้ตรงกับของคุณ เพราะสคริปต์ใช้ค่านี้เลือกแท็บ `Readings_` รายวัน กำหนดว่า "วันนี้" คือวันใด สำหรับ `Report` และใช้คำนวณสรุป
7. ในตัวแก้ไข Apps Script รัน `installTriggers` หนึ่งครั้ง (และอนุญาตสิทธิ์): จะสร้างตัวตั้งเวลารายชั่วโมงที่อัปเดต `Summary` หากอัปเดตจากสคริปต์เวอร์ชันเก่า ให้รัน `rebuildAllSummaries` หนึ่งครั้งด้วย

หลังแก้ `scrip.gs` ให้ใช้ **Deploy → Manage deployments → Edit → New version** URL จะไม่เปลี่ยน

ตอนเริ่มโปรแกรมจะส่งคำขอ `setup` พร้อมรายการอุปกรณ์ (ID + ชื่อ) และค่าเกณฑ์/เวลา **ส่วนกลาง** (`temp_min`, `temp_max`, `hum_limit`, `log_interval`, `repeat_interval`, `offline_after`) สคริปต์จะแสดงค่าเหล่านี้ในบล็อกคำอธิบายข้างแต่ละแท็บ พร้อมสร้างแท็บและลบแท็บเก่า `Daily_Summary` / `Weekly_Summary` / `Monthly_Summary` ค่าเกณฑ์รายอุปกรณ์จาก `.env` ไม่ถูกส่งไปที่สคริปต์ บล็อกคำอธิบายจึงแสดงเฉพาะเกณฑ์ส่วนกลาง และก่อนได้รับ `setup` ครั้งแรกจะแสดงค่าเริ่มต้นในสคริปต์ (2–8 °C, 80 %)

ความปลอดภัย: ตัว URL อย่างเดียวทำอะไรไม่ได้ ทุกคำขอต้องแนบ token (เทียบแบบ constant-time) ไม่ตรงจะถูกปฏิเสธก่อนแตะชีต ให้ถือทั้งสองค่าเป็นความลับ โปรแกรมจะซ่อน URL ของ deployment ในข้อความ error ค่าในเซลล์ถูกเก็บเป็นข้อความล้วน ชื่อสถานที่อย่าง `=HYPERLINK(...)` จึงไม่ถูกประมวลผลเป็นสูตร

### วิธี B — service account (Sheets API)

1. Google Cloud Console: เปิด **Google Sheets API** → สร้าง **service account** → เพิ่ม **JSON key** → บันทึกเป็น `credentials/service_account.json`
2. แชร์ชีต (**Editor**) ให้ `client_email` ของ service account
3. `pip install "gspread>=6.0"` (ไม่อยู่ใน `requirements.txt`) แล้วตั้ง `GOOGLE_SHEET_ID` (ID หรือ URL เต็ม) ใน `.env`

แท็บ `Readings`, `Events` และ `Report` (หัวตาราง, `From`/`To`, สูตรสรุป) จะถูกสร้างอัตโนมัติเมื่อเชื่อมต่อ ต่างจากวิธี A ตรงที่แท็บ `Events` **ถูกเก็บ** ไว้ด้วย โดยรับทุกเหตุการณ์ (`STATUS REPORT`, `[ONGOING]`, `[RECOVERED]`, `DEVICE OFFLINE` …) ใน `Report` คอลัมน์ `Alerts` นับแถว `Events` ที่ชื่อมีคำว่า `TOO` และ `Offline Events` นับแถวที่ชื่อ `DEVICE OFFLINE` ตรงตัว (การขาดการเชื่อมต่อสั้น ๆ) ข้อความถูกเขียนโดยนำหน้าด้วย `'` เพื่อไม่ให้ถูกประมวลผลเป็นสูตร หัวตารางและแถวรายอุปกรณ์ของ `Report` (สูงสุด 100 แถว) จะถูกเขียนใหม่ทุกครั้งที่เริ่มโปรแกรม แต่ค่า `From` / `To` ที่คุณแก้ไว้จะไม่ถูกเขียนทับ

### แท็บ (สร้างให้อัตโนมัติ)

แท็บที่สร้างโดยสคริปต์ (`scrip.gs`) หัวตารางและบล็อกคำอธิบายเป็นภาษาไทย:

| แท็บ | เนื้อหา |
|---|---|
| `Readings_YYYY-MM-DD` | 1 แท็บต่อวัน (เก็บเฉพาะเดือนปัจจุบัน) คอลัมน์: วัน-เวลา, ชื่ออุปกรณ์, รหัสอุปกรณ์, อุณหภูมิ, ความชื้น, สถานะ — บันทึก 1 แถวต่ออุปกรณ์ทุก `LOG_INTERVAL` และบันทึกทันทีเมื่อสถานะของอุปกรณ์นั้นเปลี่ยน สถานะเป็น `OK` หรือรายการคั่นด้วยจุลภาคของ `TEMP LOW` / `TEMP HIGH` / `HUMIDITY HIGH` ระหว่างอุปกรณ์ออฟไลน์ (หลังยืนยันแล้ว) สถานะ = `OFFLINE` และค่าอุณหภูมิ/ความชื้นเป็น **ค่าว่าง** พื้นหลังสลับเหลืองอ่อน/เหลืองเข้มทีละชุดข้อมูล ข้อความสถานะแยกสีตามความรุนแรง |
| `YYYY-MM` | ข้อมูลดิบของเดือนที่จบแล้ว: แท็บรายวันถูกรวมเป็นแท็บเดียว (ตรวจจำนวนแถวก่อนลบแท็บรายวัน) แท็บที่เก่ากว่า `KEEP_MONTHS` จะถูกลบ |
| `Report` | เหตุการณ์ผิดปกติของ **วันนี้** เท่านั้น เรียงใหม่สุดไว้บน: เขียนแถวใหม่เฉพาะเมื่อสถานะของอุปกรณ์เปลี่ยน (`TEMP LOW`, `TEMP HIGH`, `HUMIDITY HIGH`, `OFFLINE`, `TEMP RECOVERED`, `HUMIDITY RECOVERED`, `ONLINE`) สรุปจาก `Readings` อย่างเดียว จึงไม่บันทึกการแจ้งซ้ำ `[ONGOING]` ซ้ำที่นี่ ล้างเมื่อขึ้นวันใหม่ แถวสีเหลือง = แถวที่เพิ่มในการอัปเดตล่าสุด บล็อกด้านขวาแสดงสถานะปัจจุบันของอุปกรณ์ที่มีเหตุการณ์วันนี้ |
| `Summary` | สถิติรายวัน/สัปดาห์/เดือนในแท็บเดียว: อุณหภูมิต่ำสุด/สูงสุด/เฉลี่ย ความชื้นเฉลี่ย และจำนวนแถวใน `Readings` ที่เป็น `TEMP HIGH`, `TEMP LOW`, `HUMIDITY HIGH`, `OFFLINE` ต่ออุปกรณ์ แถว **รายวัน** = เฉพาะวันนี้, **รายสัปดาห์** = สัปดาห์จันทร์–อาทิตย์ของเดือนปัจจุบัน (ตัดที่วันที่ 1 และล้างเมื่อขึ้นเดือนใหม่), **รายเดือน** = ย้อนหลัง `KEEP_MONTHS` เดือน แถว OFFLINE ไม่นับใน min / max / avg ตัวเลข (ครั้ง) คือจำนวนแถว ไม่ใช่จำนวนเหตุการณ์ (เวลาโดยประมาณ = จำนวน × `LOG_INTERVAL`) |

หมายเหตุ:
- ชุดข้อมูล `Events` ที่โปรแกรมส่งมาจะถูกตอบรับแต่ **ไม่เก็บ** โดย Apps Script เพราะ `Readings` มีทุกการเปลี่ยนสถานะอยู่แล้ว จึงไม่มีแถว `STATUS REPORT`, `DEVICE OFFLINE` หรือ `DEVICE ONLINE` ในชีต การออฟไลน์ดูได้จากแถว `OFFLINE` ใน `Readings` และแถว `OFFLINE` / `ONLINE` ใน `Report`
- `Summary` อัปเดตโดยตัวตั้งเวลารายชั่วโมง (`installTriggers`) และอีกครั้งประมาณ 1 นาทีหลังได้ข้อมูลแรกของวันใหม่ ช่วงปัจจุบัน (วัน/สัปดาห์/เดือนนี้) จึงอาจช้าได้ถึง 1 ชั่วโมง
- ระยะเก็บข้อมูลกำหนดโดย `KEEP_MONTHS` ในสคริปต์ (ค่าเริ่มต้น 12 รวมเดือนปัจจุบัน; `0` = ไม่ลบ) เซลล์วัน-เวลาใช้ time zone ของสเปรดชีต

### คิวข้อมูลถาวรในเครื่อง (Local spool)

ทุก reading และ event จะถูกเขียนลงไฟล์ SQLite ในเครื่อง (`data/spool.db`) ก่อน และจะทำเครื่องหมายว่า "ส่งแล้ว" ก็ต่อเมื่อ backend ยืนยันชุดข้อมูลนั้นแล้ว ดังนั้นแม้เครื่องดับ รีบูต หรือ Sheets ล่มนาน ข้อมูลก็ไม่หาย ไฟล์นี้ยังเป็นสำเนาถาวรของข้อมูลทั้งหมดในเครื่องด้วย

ส่งออกได้ตลอดเวลา:

```bash
python -m app.export_spool readings.csv                 # readings ทั้งหมด
python -m app.export_spool events.csv events            # events ทั้งหมด
python -m app.export_spool out.csv readings 2026-11-01  # ตั้งแต่วันที่กำหนด
```

พฤติกรรมการบันทึก:
- ค่าที่อ่านได้จะถูกจำกัดที่ 1 แถวต่ออุปกรณ์ทุก `LOG_INTERVAL` ยกเว้นการอ่านครั้งแรกของอุปกรณ์และเมื่อสถานะเปลี่ยน (เช่น `OK` → `TEMP HIGH`) จะบันทึกทันที
- ข้อมูลถูกพักใน spool ในเครื่องและส่งครั้งเดียวต่อรอบการอ่าน (ส่ง readings ก่อน แล้วจึง events) สูงสุด 1000 รายการต่อคำขอ และไม่เกิน 3 คำขอต่อประเภทต่อรอบ (ข้อมูลค้างจำนวนมากจะทยอยส่งหลายรอบ) หากเชื่อมต่อ Google ไม่ได้ การตรวจสอบและแจ้งเตือนยังทำงานต่อ โดยเก็บข้อมูลไว้ใน spool และลองใหม่ทุก 60 วินาที ข้อมูลที่ยังไม่ส่งจากการรันครั้งก่อนจะถูกส่งหลังรีสตาร์ต (`Local spool: N unsent record(s) …`)
- Apps Script: ทุกชุดข้อมูลมี ID และสคริปต์จะข้ามชุดที่เคยเขียนแล้ว (ภายใน 6 ชั่วโมง) การส่งซ้ำหลัง timeout จึงไม่เกิดแถวซ้ำ
- คำขอมี timeout: Apps Script เชื่อมต่อ 10 วินาที + รอผลตอบกลับ 30 วินาที (รองรับ cold start), Sheets API 15 วินาที เมื่อ timeout จะจัดการเหมือนการเขียนล้มเหลวทั่วไป (เก็บไว้แล้วลองใหม่ภายหลัง)
- รายการที่ส่งสำเร็จแล้วจะอยู่ใน spool 400 วัน แล้วถูกล้างทิ้ง (ตรวจทุก 6 ชม.) หากเปิด `data/spool.db` ไม่ได้ ระบบจะใช้ spool ในหน่วยความจำแทน (`Local spool unavailable …`) และข้อมูลที่ยังไม่ส่งจะหายเมื่อรีสตาร์ต
- เวลาถูกส่งพร้อม UTC offset สคริปต์เลือกแท็บรายวันและกำหนดว่า "วันนี้" ตาม time zone ของสเปรดชีต

## ค่าเกณฑ์และช่วงเวลา

ตั้งใน `.env` (ดูหัวข้อ *เกณฑ์และช่วงเวลาส่วนกลาง*) ตัวแปรที่ไม่ได้ตั้งจะใช้ค่าเริ่มต้นใน `app/config.py` ค่าเกณฑ์อุณหภูมิ/ความชื้นรายอุปกรณ์ตั้งใน `.env` ได้ด้วย (ดูหัวข้ออุปกรณ์)

| ค่า | ตัวแปร `.env` | ค่าเริ่มต้น | ความหมาย |
|---|---|---|---|
| `Thresholds.temp_min` | `TUYA_TEMP_MIN` | 2.0 °C | อุณหภูมิต่ำสุดที่ยอมรับได้ |
| `Thresholds.temp_max` | `TUYA_TEMP_MAX` | 8.0 °C | อุณหภูมิสูงสุดที่ยอมรับได้ |
| `Thresholds.hum_limit` | `TUYA_HUM_LIMIT` | 80.0 % | ความชื้นสูงสุดที่ยอมรับได้ |
| `Timing.interval` | `POLL_INTERVAL` | 60 วินาที | ความถี่ในการอ่านค่าเซ็นเซอร์ |
| `Timing.alert_repeat_interval` | `ALERT_REPEAT_INTERVAL` | 300 วินาที (5 นาที) | ระยะห่างขั้นต่ำระหว่างข้อความ `[ONGOING]` (แยกตามชนิดแจ้งเตือน) |
| `Timing.report_interval` | `REPORT_INTERVAL` | 21600 วินาที (6 ชม.) | ความถี่ของ `STATUS REPORT` (ใช้เมื่อ `REPORT_TIMES` ว่าง) |
| `Timing.offline_confirm_polls` | `OFFLINE_CONFIRM_POLLS` | 2 | จำนวนรอบที่ออฟไลน์ติดกันก่อนยืนยันว่าอุปกรณ์ออฟไลน์ |
| `Timing.offline_alert_after` | `OFFLINE_ALERT_AFTER` | 900 วินาที (15 นาที) | ออฟไลน์นาน → ส่ง DEVICE OFFLINE หนึ่งครั้ง (0 = ไม่ส่ง) |
| `Timing.read_fail_alert_polls` | `READ_FAIL_ALERT_POLLS` | 5 | อ่านจาก Cloud ไม่สำเร็จติดต่อกัน → ส่ง CANNOT READ DEVICE |
| `Timing.alert_confirm_polls` | `ALERT_CONFIRM_POLLS` | 1 | จำนวนรอบที่ค่าผิดปกติติดต่อกันก่อนส่งแจ้งเตือนครั้งแรก |
| `Timing.report_times` | `REPORT_TIMES` | ว่าง | เวลาส่ง `STATUS REPORT` รายวันแบบกำหนดเอง (`HH:MM,...`) ว่าง = ใช้ `REPORT_INTERVAL` |
| `Timing.report_catchup` | `REPORT_CATCHUP` | 1800 วินาที (30 นาที) | รายงานตามเวลาที่พลาดไป ยังส่งได้ช้าไม่เกินเท่านี้ |
| `Timing.report_all` | `REPORT_ALL` | 0 | `1` = ส่งรายงานให้อุปกรณ์ที่ผิดปกติและออฟไลน์ด้วย |

## พฤติกรรมของระบบ

ข้อความส่งแยกรายอุปกรณ์ แต่ละข้อความเป็น LINE Flex Message และ/หรือข้อความ Telegram ที่มีหัวข้อ, สถานที่, Device ID, อุณหภูมิ, ความชื้น, สถานะการเชื่อมต่อ, รายละเอียด, เวลา และสำหรับแจ้งเตือนใหม่และ `[ONGOING]` จะมีข้อควรปฏิบัติ: เป็นส่วนท้ายข้อความใน LINE และเป็นปุ่มคู่มือใต้ข้อความใน Telegram (ดูหัวข้อ *ปุ่มคู่มือใน Telegram*)

### แจ้งเตือนอุณหภูมิ / ความชื้น

- **แจ้งเตือนใหม่**: ส่งครั้งเดียวเมื่อค่าเกินเกณฑ์และอยู่เกินเกณฑ์ติดต่อกันครบ `ALERT_CONFIRM_POLLS` รอบ — `TEMPERATURE TOO LOW`, `TEMPERATURE TOO HIGH` หรือ `HUMIDITY TOO HIGH` โดยหัวข้อมี**เวลาเริ่มต้นจริง** เช่น `TEMPERATURE TOO HIGH (started 14:03:21)` (ไม่มีแท็ก) รายละเอียดแสดงเกณฑ์ และช่วงที่ยอมรับได้ (กรณีอุณหภูมิ)
- **แจ้งซ้ำ `[ONGOING]`**: ขณะค่ายังผิดปกติ จะแจ้งซ้ำทุก `ALERT_REPEAT_INTERVAL` (ตัวจับเวลา**แยกตามชนิดแจ้งเตือน**) โดยหัวข้อแสดงเวลาเริ่มต้นเดิม และรายละเอียดแสดงระยะเวลาที่ผิดปกติ
- **แจ้งกลับสู่ปกติ `[RECOVERED]`**: ส่งครั้งเดียวเมื่อค่ากลับเข้าช่วงที่ยอมรับได้ พร้อมระยะเวลารวมของปัญหา
- **การจัดเธรดใน Telegram**: ใน Telegram ข้อความ `[ONGOING]` และ `[RECOVERED]` จะส่งเป็นการ reply ข้อความที่เริ่มเหตุการณ์นั้น ทำให้แต่ละเหตุการณ์รวมเป็นเธรดเดียว (LINE ไม่มีเธรด) ความเชื่อมโยงระหว่างข้อความเก็บในหน่วยความจำเท่านั้น หลังรีสตาร์ตหรือหากข้อความเริ่มต้นไม่เคยส่งสำเร็จ จะส่งเป็นข้อความธรรมดา
- **หนึ่งข้อความต่อหนึ่งเหตุการณ์**: หากหลายเงื่อนไขเปลี่ยนในรอบเดียวกัน แต่ละเงื่อนไขจะส่งเป็นข้อความของตัวเอง (ลำดับ: อุณหภูมิต่ำ → อุณหภูมิสูง → ความชื้น)

### ออฟไลน์และการเชื่อมต่อ

- ทุกรอบจะตรวจสถานะออนไลน์ของอุปกรณ์ก่อน เมื่ออุปกรณ์ออฟไลน์ Cloud จะยังคืนค่า **ที่แคชไว้ล่าสุด** ระบบจึง **ไม่นำมาประเมิน แสดง หรือบันทึก** เป็นอุณหภูมิ/ความชื้น
- เมื่อออฟไลน์ติดกันครบ `OFFLINE_CONFIRM_POLLS` รอบ ระบบจะยืนยันว่าอุปกรณ์ออฟไลน์
- **การออฟไลน์สั้น ๆ** จะเงียบใน LINE/Telegram (บันทึกเฉพาะใน Events log / spool ในเครื่อง)
- **การออฟไลน์นาน** (`OFFLINE_ALERT_AFTER` วินาทีนับจากรอบแรกที่ออฟไลน์, ค่าเริ่มต้น 15 นาที) → ส่งแจ้งเตือน **DEVICE OFFLINE** จริงหนึ่งครั้ง เมื่อกลับมาออนไลน์ → ส่ง **[RECOVERED] DEVICE ONLINE** พร้อมระยะเวลารวมที่ออฟไลน์
- การเตือนออฟไลน์แบบซ้ำตามรอบเป็นแบบเงียบโดยออกแบบ (ใช้ตัวจับเวลาภายในเท่านั้น)

### อ่านค่าไม่ได้ (API / เครือข่าย)

- หากเรียก Tuya Cloud ไม่สำเร็จติดต่อกันครบ `READ_FAIL_ALERT_POLLS` รอบ → ส่ง **CANNOT READ DEVICE** หนึ่งครั้ง
- เมื่อได้ข้อมูลกลับมา → ส่ง **[RECOVERED] DEVICE READABLE AGAIN**

### รายงานสถานะ

- **`STATUS REPORT`** ส่งแยกรายอุปกรณ์ ใช้ตัวจับเวลาของตัวเองและไม่ถูกกระทบโดยการแจ้งเตือน มี 2 แบบ:
  - **ตามรอบเวลา** (ค่าเริ่มต้น): ทุก `REPORT_INTERVAL` (6 ชม.) ตัวจับเวลาเริ่มนับตอนเปิดโปรแกรม รายงานแรกจึงมาหลังเริ่ม/รีสตาร์ตครบ 1 รอบ
  - **ตามเวลานาฬิกา**: ตั้ง `REPORT_TIMES` (เช่น `08:00,14:00,20:00`) เพื่อส่งรายงานต่ออุปกรณ์ที่แต่ละเวลา รอบที่พลาด (เช่น รีสตาร์ต) ยังส่งได้ช้าไม่เกิน `REPORT_CATCHUP` (30 นาที) เกินแล้วจะข้ามไปรอบถัดไป รอบที่ส่งล่าสุดถูกบันทึกใน `data/state.json` จึงไม่ส่งรอบเดิมซ้ำหลังรีสตาร์ต
- **อุปกรณ์ที่ได้รับรายงาน**: ค่าเริ่มต้น (`REPORT_ALL=0`) เฉพาะอุปกรณ์ที่อยู่ในเกณฑ์ทั้งหมด (อุปกรณ์ที่ผิดปกติจะได้รับแจ้งเตือนและแจ้งซ้ำแทน) เมื่อ `REPORT_ALL=1` ทุกอุปกรณ์จะได้รับรายงาน: `STATUS REPORT` (ปกติ), `STATUS REPORT (TEMP HIGH)` / `(TEMP LOW)` / `(HUMIDITY HIGH)` (ผิดปกติ) หรือ `STATUS REPORT (OFFLINE)` (ออฟไลน์ที่ยืนยันแล้ว ไม่แสดงค่า)
- รายงานไม่มีข้อควรปฏิบัติ/ปุ่มคู่มือ ไม่เป็นเธรดใน Telegram และถูกบันทึกใน Events log อุปกรณ์ที่อ่านข้อมูลไม่ได้ (`CANNOT READ DEVICE`) จะไม่มีรายงาน

### ปุ่มคู่มือใน Telegram

แจ้งเตือนใหม่และ `[ONGOING]` ของ **อุณหภูมิต่ำเกินไป**, **อุณหภูมิสูงเกินไป** และ **อุปกรณ์ออฟไลน์** จะมีปุ่มใต้ข้อความ (ไม่มีในข้อความ `[RECOVERED]`, `STATUS REPORT`, `HUMIDITY TOO HIGH` และ `CANNOT READ DEVICE`):

```
[📋 ข้อควรปฏิบัติเบื้องต้น]                  → เปิดหน้าคู่มือ
[⚡ ข้อควรปฏิบัติกรณีไฟฟ้าดับ]                → สลับปุ่มเป็น:
      [ไฟฟ้าดับไม่เกิน 1 ชั่วโมง]               → เปิดหน้าคู่มือ
      [ไฟฟ้าดับเกิน 1 ชั่วโมง]                  → เปิดหน้าคู่มือ
      [⬅ กลับ]                                   → กลับไปปุ่มหลัก
[🧊 ข้อควรปฏิบัติกรณีตู้เย็นเก็บวัคซีนเสีย]   → เปิดหน้าคู่มือ
```

- หน้าคู่มือ (`basic`, `power_short`, `power_long`, `fridge`) โฮสต์บน [Telegraph](https://telegra.ph) และเปิดในเบราว์เซอร์ในแอป Telegram สร้างตอนเริ่มโปรแกรม และแก้ไขเฉพาะเมื่อข้อความใน `app/guide_pages.py` (`GUIDE_PAGES`) เปลี่ยน (ตรวจด้วย hash) Access token และ URL ของหน้าเก็บใน `data/telegraph.json` ซึ่งไม่ควรขึ้น git
- หากเข้า Telegraph ไม่ได้ ระบบยังทำงานต่อ และจะลองสร้างหน้าใหม่ (ไม่เกิน 1 ครั้งต่อนาที เมื่อมีการส่งแจ้งเตือนที่ต้องมีปุ่ม) ปุ่มที่หน้ายังไม่พร้อมจะไม่แสดง
- การกดปุ่มถูกจัดการโดยเธรดเบื้องหลังที่ long poll `getUpdates` (25 วินาที) เมนูย่อยไฟฟ้าดับจึงเปิด/ปิดได้ภายในไม่กี่วินาที ไม่ต้องรอรอบอ่านค่า และรับเฉพาะการกดจากแชทที่ตั้งไว้ใน `TELEGRAM_CHAT_ID` เพราะใช้ `getUpdates` บอทจึงต้องไม่ตั้ง webhook และโปรแกรมอื่นต้องไม่ poll token เดียวกัน (Telegram จะตอบ `409`)
- เนื้อหาคู่มือเป็นภาษาไทย ควรให้ผู้รับผิดชอบด้านยา/วัคซีนของโรงพยาบาลตรวจสอบก่อนใช้งานจริง และทุกหน้าลงท้ายด้วยหมายเหตุให้ยึดแนวทางและ SOP ของโรงพยาบาลเป็นหลัก แก้ไขที่ `GUIDE_PAGES` ใน `guide_pages.py` แล้วรีสตาร์ต
- LINE ไม่มีปุ่ม จึงแสดงข้อควรปฏิบัติเป็นข้อความท้ายแจ้งเตือน (`PRECAUTION_LINES`) แทน

### การส่ง การลองใหม่ และสถานะ

- สถานะแจ้งเตือน ตัวจับเวลา และ Events log จะอัปเดตก็ต่อเมื่ออย่างน้อย 1 ช่องทางที่เปิดใช้งานตอบรับสำเร็จ (LINE HTTP 200 / Telegram `ok: true`) หากส่งไม่สำเร็จจะลองใหม่ในรอบถัดไป
- เมื่อเปิดทั้งสองช่องทาง ถือว่าส่งสำเร็จหากช่องทางใดช่องทางหนึ่งรับ และทุกช่องทางจะได้รับข้อความเสมอ ช่องทางที่พลาดขณะอีกช่องทางส่งสำเร็จจะเก็บคิวเล็ก ๆ ไว้ (สูงสุด 20 ข้อความ ทิ้งเมื่อเก่ากว่า 30 นาที) แล้วส่งซ้ำภายหลังโดยนำหน้าด้วย `[DELAYED]` และรอ 60 วินาทีก่อนลองใหม่ขณะช่องทางนั้นยังใช้ไม่ได้ หากทุกช่องทางล้มเหลวจะไม่เข้าคิว: ระบบลองส่งเหตุการณ์นั้นใหม่ในรอบถัดไปเอง
- **การเก็บสถานะข้ามรีสตาร์ต**: latch ของแจ้งเตือน (`temp_low_alert` …), เวลาเริ่มต้นจริง (`*_since`), สถานะออนไลน์/ออฟไลน์ (`online`, `offline_since`, `offline_alert_since`) และรอบรายงานที่ส่งล่าสุด (`last_report_slot`) จะถูกบันทึกลง `data/state.json` หลังทุกรอบที่มีการเปลี่ยนแปลง (เขียนแบบ atomic) หลังรีสตาร์ตโปรแกรมจะคืนค่าเหล่านี้ (ไฟล์เก่ากว่า 72 ชม. จะถูกเพิกเฉย) อุปกรณ์ที่ยังผิดปกติจะดำเนินเหตุการณ์เดิมต่อ ไม่ถูกแจ้งเป็นแจ้งเตือนใหม่ แต่เพราะตัวจับเวลาแจ้งซ้ำไม่ถูกบันทึก จึงส่ง `[ONGOING]` ทันทีในรอบอ่านแรกหลังรีสตาร์ต สิ่งที่ไม่ถูกบันทึก: ตัวนับยืนยัน (`ALERT_CONFIRM_POLLS`, ตัวนับออฟไลน์และอ่านไม่ได้), ตัวจับเวลารายงานแบบรอบ และเธรดการ reply ใน Telegram
- ล็อก instance เดียว (`data/monitor.lock`) ป้องกันไม่ให้รันซ้ำแล้วทำให้แจ้งเตือน/แถวข้อมูลซ้ำ

### รายละเอียดอื่น

- **ลำดับการอ่าน**: แต่ละรอบจะอ่านอุปกรณ์ที่ออนไลน์อยู่ (หรือยังไม่เคยอ่าน) ก่อน และอ่านตัวที่ออฟไลน์อยู่ท้ายสุด ตัวที่ช้าหรือออฟไลน์จึงไม่หน่วงตัวอื่น
- **จังหวะรอบอ่านค่า**: เวลาพักหลังแต่ละรอบคือ `Timing.interval` ลบด้วยเวลาที่รอบนั้นใช้ไป ทำให้รอบอ่านสม่ำเสมอไม่เลื่อนสะสม
- **การจัดการข้อผิดพลาด**: อุปกรณ์ตัวใดอ่านค่าไม่ได้ ไม่กระทบการตรวจสอบตัวอื่น Tuya client จะเชื่อมต่อใหม่ (และลองคำขอนั้นซ้ำ 1 ครั้ง) เฉพาะเมื่อเครือข่ายล้มเหลวหรือ token หมดอายุ (code `1010`) ส่วน error อื่นของ API เช่น `1106` ไม่มีสิทธิ์ จะรายงานโดยไม่เชื่อมต่อใหม่ การเชื่อมต่อใหม่จะแทนที่ตัวเก่าเมื่อสำเร็จเท่านั้น หากอ่านอุปกรณ์ไม่ได้เลยติดกัน 3 รอบจะเชื่อมต่อใหม่ และข้อผิดพลาดที่ไม่คาดคิดในลูปก็จะทำให้เชื่อมต่อใหม่เช่นกัน คำขอ Tuya แต่ละครั้งมี timeout 30 วินาที (การเชื่อมต่อที่ค้างจะไม่ทำให้โปรแกรมค้าง) หลังคำขอล้มเหลว คำขอถัดไปจะล้มเหลวทันทีนาน 15 วินาที (เครือข่ายล่มจึงเสียเวลา timeout 1 ครั้งต่อรอบ ไม่ใช่ 1 ครั้งต่ออุปกรณ์) การเชื่อมต่อใหม่อัตโนมัติทำได้ไม่เกิน 1 ครั้งต่อ 30 วินาที ตอนเริ่มโปรแกรมจะลองเชื่อมต่อ Tuya ครั้งแรกซ้ำทุก 30 วินาทีจนสำเร็จ (เช่น เครื่องบูตก่อนเครือข่ายพร้อม) ค่าที่อยู่นอกช่วง −40…100 °C หรือ 0…100 %RH ถือว่าไม่ถูกต้องและจัดเป็นการอ่านล้มเหลว
- **ข้อผิดพลาดของการบันทึก** (Apps Script / Sheets) ไม่ขัดจังหวะการตรวจสอบ
- **ข้อควรปฏิบัติ**: ใน LINE ข้อความแจ้งเตือนใหม่และ `[ONGOING]` ต่อท้ายด้วยส่วน **📋 ข้อควรปฏิบัติ** ส่วนข้อความ `[RECOVERED]` และ `STATUS REPORT` ไม่มีส่วนนี้ ข้อความกำหนดใน `PRECAUTION_LINES` ที่ `app/line_notifier.py` — ปรับให้ตรงกับขั้นตอนจริงของสถานที่ ข้อความ Telegram ไม่มีส่วนนี้ แต่ใช้ปุ่มคู่มือแทน (ดูหัวข้อ *ปุ่มคู่มือใน Telegram*)
- **รูปแบบ Telegram**: สีหัวข้อของ LINE ถูกแปลงเป็นอีโมจิสถานะ (🔵 ต่ำ, 🔴 สูง, 🟠 ความชื้น, 🟢 ปกติ/กลับสู่ปกติ, ⚫ ออฟไลน์ / อ่านไม่ได้ / อื่น ๆ) ข้อความเป็น HTML จำกัด 4096 ตัวอักษร (รายละเอียดไม่เกิน 2000) เมื่อได้ HTTP 429 ระบบจะรอไม่เกิน 10 วินาทีแล้วลองใหม่ 1 ครั้ง หากต้องรอนานกว่านั้นจะปล่อยให้รอบถัดไปลองใหม่ Bot token จะถูกซ่อนในข้อความ error
- **ข้อความใน console**: 1 บรรทัดต่ออุปกรณ์ต่อรอบ — `เวลา | ชื่อ | ONLINE | Temperature | Humidity` หรือ `OFFLINE since …` (แสดง `confirming n/N` จนกว่าจะยืนยัน) และมีอีกบรรทัดทุกครั้งที่ส่งข้อความแจ้งเตือน
- **ข้อมูลจาก Tuya**: สถานะออนไลน์อ่านจาก `GET /v1.0/iot-03/devices/{id}` (ฟิลด์ `online`) ค่าเซ็นเซอร์อ่านจาก `status` ในผลลัพธ์นั้นถ้ามี ไม่เช่นนั้นเรียก `/status`: `va_temperature` / `va_humidity` หารด้วย 10 ใช้ Tuya API 1–2 ครั้งต่ออุปกรณ์ต่อรอบ ควรตรวจโควตาของแพ็กเกจ Tuya หรือเพิ่ม `POLL_INTERVAL`
- หากอ่านสถานะออนไลน์ไม่ได้ (API ผิดพลาด / ไม่มีสิทธิ์) จะข้ามอุปกรณ์นั้นในรอบนั้น และไม่รายงานหรือบันทึกอะไร (ตัวนับ read-fail ยังเพิ่มขึ้น)

## แก้ปัญหาเบื้องต้น

| อาการ | สิ่งที่ต้องตรวจ |
|---|---|
| `Configuration error: Missing .env settings` | กรอกค่าที่จำเป็นใน `.env` ให้ครบ |
| `Missing .env settings for LINE / Telegram: …` | ช่องทางหนึ่งตั้งค่าไม่ครบคู่ ให้ตั้งทั้งคู่หรือไม่ตั้งเลย |
| `No notification channel configured` | ตั้งค่า LINE และ/หรือ Telegram |
| `No Tuya devices configured` / `Duplicate Tuya Device ID` | ตั้ง `TUYA_DEVICE_ID_n` อย่างน้อย 1 ตัว และแต่ละ ID ต้องไม่ซ้ำ |
| `TUYA_… must be a number` / `must be lower than` | ตัวแปรเกณฑ์ (ส่วนกลางและรายอุปกรณ์): ต้องเป็นตัวเลข, min ต่ำกว่า max, ความชื้น 0–100 |
| `POLL_INTERVAL` / `ALERT_REPEAT_INTERVAL` / … `must be an integer` / `greater than 0` | ใช้จำนวนเต็มที่มากกว่า 0 (หรือ ≥ 0 สำหรับ `OFFLINE_ALERT_AFTER`) |
| `REPORT_TIMES must be HH:MM …` / `REPORT_CATCHUP must be at least POLL_INTERVAL` / `REPORT_ALL must be 0 or 1` | `REPORT_TIMES`: ค่า `HH:MM` คั่นด้วยจุลภาค, `REPORT_CATCHUP` ≥ `POLL_INTERVAL`, `REPORT_ALL`: 0 หรือ 1 |
| `HEARTBEAT_URL must start with https://` | ใช้ URL เต็มที่ขึ้นต้นด้วย `https://` (หรือ `http://`) |
| `Tuya API Error` | Access ID/Secret, endpoint ตรงกับภูมิภาค, อุปกรณ์ผูกกับโปรเจกต์ Cloud แล้ว |
| `Attempting to reconnect to Tuya Cloud…` / `Tuya reconnect failed` | เครือข่ายหรือข้อมูลรับรอง โปรแกรมจะพยายามต่อไป |
| `No devices readable (failure n/3)` | เครือข่ายหรือ Tuya ขัดข้อง จะเชื่อมต่อใหม่เมื่อครบ 3 |
| `LINE Error ... 401/403` | Channel Access Token ถูกต้อง และบอทอยู่ในกลุ่มแล้ว |
| `LINE rate/monthly message limit reached` (HTTP 429) | โควตาข้อความ LINE หมด การแจ้งเตือนยังส่งทาง Telegram ต่อได้หากเปิดใช้งานอยู่ |
| `Telegram Error ... 401` | Bot token ไม่ถูกต้อง |
| `Telegram Error ... 400/403` | Chat ID ผิด หรือบอทไม่ได้อยู่ในแชท/ไม่มีสิทธิ์ส่งข้อความ |
| `Telegram Error ... 429` | ติด rate limit จะลองใหม่ในรอบถัดไปเมื่อต้องรอนานกว่า 10 วินาที |
| `Telegram poll error (retry soon)` / `HTTP 409` | ตัวรับการกดปุ่มคู่มือ: บอทตั้ง webhook ไว้ หรือมีโปรแกรมอื่น poll token เดียวกันอยู่ ให้ลบ webhook / หยุดตัวที่ poll อยู่ |
| `Guide pages (Telegraph) not ready, will retry` | เข้า telegra.ph ไม่ได้ ระบบลองใหม่ไม่เกิน 1 ครั้งต่อนาทีเมื่อมีแจ้งเตือนที่ต้องมีปุ่ม ปุ่มที่ไม่มีหน้าจะไม่แสดง |
| แจ้งเตือน Telegram ไม่มีปุ่มคู่มือ | ปุ่มมีเฉพาะแจ้งเตือนใหม่ / `[ONGOING]` ของอุณหภูมิต่ำ อุณหภูมิสูง และออฟไลน์ ตรวจ log หา error ของ Telegraph และไฟล์ `data/telegraph.json` |
| `Apps Script ... unauthorized` | `GOOGLE_APPS_SCRIPT_TOKEN` ต้องตรงกับ Script property `API_TOKEN` |
| `Response is not JSON` | Deploy Web App ใหม่: Execute as **Me**, สิทธิ์เข้าถึง **Anyone** และใช้ URL ที่ลงท้าย `/exec` |
| `GOOGLE_APPS_SCRIPT_URL must be the Web App URL` | URL ต้องขึ้นต้นด้วย `https://script.google.com/` |
| `Report` / `Summary` ว่างหรือไม่อัปเดต (วิธี A) | `Report` จะมีแถวเมื่ออุปกรณ์เปลี่ยนสถานะในวันนี้เท่านั้น ส่วน `Summary` ให้รัน `installTriggers` หนึ่งครั้ง (อัปเดตรายชั่วโมง) และ `rebuildAllSummaries` หลังอัปเดตสคริปต์ และตรวจ time zone ของสเปรดชีต |
| `Apps Script error: Each row needs 6 columns` / `Invalid timestamp` / `Unknown sheet` | สคริปต์กับ `apps_script_logger.py` เวอร์ชันไม่ตรงกัน: deploy สคริปต์ปัจจุบันใหม่ (**New version**) |
| `Google Sheets unavailable` | (วิธี B) เปิด Sheets API แล้ว, แชร์ชีตให้ `client_email` เป็น Editor, `GOOGLE_SHEET_ID` และ path ของ JSON ถูกต้อง, ติดตั้ง `gspread` แล้ว |
| `Google service account file not found` | ตรวจ `GOOGLE_SERVICE_ACCOUNT_FILE` |
| `… unavailable (monitoring continues, retry in 60s)` / `write failed (will retry)` | ระบบบันทึกขัดข้อง ข้อมูลยังอยู่ใน spool ในเครื่องและจะลองใหม่ |
| `Another monitor instance is already running` | อนุญาตให้รันได้เพียง 1 instance เท่านั้น ปิดตัวอื่นก่อน |
| `log/monitor.log` มีน้อยหรือไม่มีเลย | เป็นเรื่องปกติ: ไฟล์นี้เก็บเฉพาะบรรทัดเริ่มต้น/กลับสู่ปกติและปัญหา รัน `python main.py` ใน terminal เพื่อดูทุกบรรทัด |
| `Sensor data is incomplete` | data point code ไม่ตรงกับ `va_temperature` / `va_humidity` |
| `Online status missing in device info` / `Unable to read device` | โปรเจกต์ Cloud ต้องได้รับสิทธิ์ API *Device Management* (error `1106` = ไม่มีสิทธิ์) ตรวจ Device ID และ data center |