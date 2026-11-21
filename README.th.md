# Tuya T307 Monitor → LINE / Telegram

โปรแกรมอ่านค่าอุณหภูมิ/ความชื้นจากเซ็นเซอร์ Tuya T307 ผ่าน Tuya Cloud
แล้วส่ง **แจ้งเตือนใหม่ แจ้งเตือนซ้ำขณะยังผิดปกติ แจ้งกลับสู่ปกติ และรายงานสถานะตามรอบ**
เข้ากลุ่ม LINE (Flex Message) และ/หรือแชท Telegram (เนื้อหาและรูปแบบเดียวกัน)
พร้อมบันทึกค่าที่อ่านได้ทุกครั้ง (วันที่/เวลา, สถานที่, ค่าที่วัดได้, สถานะ) และเหตุการณ์ทั้งหมดลง Google Sheets
รองรับสูงสุด 10 อุปกรณ์ โดยแต่ละตัวมีสถานะแจ้งเตือนแยกกัน และตั้งค่าเกณฑ์แยกรายอุปกรณ์ได้

🇬🇧 English version: [README.md](README.md)

## โครงสร้างโปรเจกต์

```
tuya_monitor/
├── main.py                  # จุดเริ่มต้น (python main.py)
├── requirements.txt
├── .env                     # ค่าตั้งและความลับของคุณ (ไม่ขึ้น git, สร้างเอง)
├── .gitignore
├── StartMonitor.bat         # Windows: เริ่มโปรแกรม
├── StopMonitor.bat          # Windows: หยุดโปรแกรม
├── log/
│   ├── Start_bot_log.txt    # ผลลัพธ์ที่ StartMonitor.bat บันทึก
│   ├── Start_error_log.txt  # ข้อผิดพลาดที่ StartMonitor.bat บันทึก
│   └── Stop_bot_log.txt     # ผลลัพธ์ที่ StopMonitor.bat บันทึก
├── README.md
├── README.th.md
└── app/
    ├── __init__.py
    ├── config.py            # โหลด/ตรวจ .env, ค่าเกณฑ์, ช่วงเวลา, รายการอุปกรณ์
    ├── monitor.py           # ลูปอ่านค่าเซ็นเซอร์ (run)
    ├── models.py            # Device, Reading, DeviceSnapshot, DeviceState
    ├── tuya_client.py       # เชื่อมต่อ Tuya Cloud, read_device / read_sensor, เชื่อมต่อใหม่อัตโนมัติ
    ├── line_notifier.py     # สร้าง Flex Message + ส่ง LINE push (และเก็บข้อความที่ใช้ร่วมกัน)
    ├── telegram_notifier.py # สร้างข้อความเนื้อหาเดียวกันเป็น HTML + ส่ง Telegram sendMessage
    ├── notifier.py          # Notifier interface + MultiNotifier (ส่งทุกช่องทางพร้อมกัน)
    ├── alerts.py            # ตรรกะแจ้งเตือน / แจ้งซ้ำ / กลับสู่ปกติ + รายงานสถานะตามรอบ
    ├── data_logger.py       # buffer, จำกัดความถี่, retry, ชุดข้อมูลแบบไม่ซ้ำ (ใช้ร่วม)
    ├── apps_script_logger.py # แบบ A: Apps Script Web App
    └── sheets_logger.py     # แบบ B: Sheets API + service account
```

ไฟล์/โฟลเดอร์ต่อไปนี้ใช้เฉพาะการบันทึกลง Google Sheets และ **ยังไม่มีในโฟลเดอร์ปัจจุบัน** — สร้างเพิ่มเมื่อเลือกใช้วิธีนั้น:

| Path | ใช้กับ |
|---|---|
| `apps_script/Code.gs`, `apps_script/appsscript.json` | วิธี A (Apps Script): วางในตัวแก้ไข Apps Script ของชีต |
| `credentials/service_account.json` | วิธี B (service account), ไม่ขึ้น git |

ลำดับการทำงาน: `main.py` → `config.load_settings()` → `monitor.run()` →
`TuyaClient.read_device()` → `alerts.process_device()` → `MultiNotifier.send_flex()` →
`LineNotifier` / `TelegramNotifier` ส่วนค่าที่อ่านและเหตุการณ์จะส่งเข้า data logger ซึ่งถูก flush หนึ่งครั้งต่อรอบ

## การติดตั้งและรัน

แนะนำ Python 3.10 ขึ้นไป

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt  # requests, python-dotenv, tuya-connector-python
# สร้างไฟล์ .env ที่โฟลเดอร์หลัก (ดูตารางด้านล่าง)
python main.py
```

หยุดโปรแกรมด้วย `Ctrl+C` (ระบบจะพยายามส่งข้อมูลบันทึกที่ค้างอยู่อีกครั้งก่อนปิด)

บน Windows ใช้ `StartMonitor.bat` / `StopMonitor.bat` ได้ ผลลัพธ์จะถูกเขียนลงไฟล์ในโฟลเดอร์ `log/`

โปรแกรมอ่าน `.env` จากโฟลเดอร์หลักของโปรเจกต์ก่อน แล้วจึงอ่านจากตำแหน่งค้นหาเริ่มต้น (ค่าที่ตั้งไว้แล้วจะไม่ถูกเขียนทับ)

## การตั้งค่า (.env)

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

### อุปกรณ์ (สูงสุด 10 ตัว)

| ตัวแปร | จำเป็น | คำอธิบาย |
|---|---|---|
| `TUYA_DEVICE_ID_1` … `_10` | อย่างน้อย 1 ตัว | Device ID ของอุปกรณ์ (ใช้ `TUYA_DEVICE_ID` แบบเดิมสำหรับตัวที่ 1 ได้) |
| `TUYA_DEVICE_NAME_1` … `_10` | ไม่บังคับ | ชื่อที่แสดง / สถานที่ ตัวที่ 1 รองรับ `TUYA_DEVICE_NAME` / `LOCATION_NAME` ด้วย ค่าเริ่มต้น: `T307 Device N` |
| `TUYA_TEMP_MIN_1` … `_10` | ไม่บังคับ | อุณหภูมิต่ำสุดเฉพาะอุปกรณ์ (°C) |
| `TUYA_TEMP_MAX_1` … `_10` | ไม่บังคับ | อุณหภูมิสูงสุดเฉพาะอุปกรณ์ (°C) |
| `TUYA_HUM_LIMIT_1` … `_10` | ไม่บังคับ | ความชื้นสูงสุดเฉพาะอุปกรณ์ (%, 0–100) |

ค่าเกณฑ์รายอุปกรณ์ไม่บังคับและตั้งแยกกันได้ ตัวแปรที่ไม่ได้ตั้งจะใช้ค่าเริ่มต้นจาก `Thresholds` ค่าต้องเป็นตัวเลขจำกัด และเมื่อมีการตั้งค่าแทนที่ตัวใดตัวหนึ่ง `TUYA_TEMP_MIN_n` ต้องต่ำกว่า `TUYA_TEMP_MAX_n` (ตรวจหลังรวมกับค่าเริ่มต้นแล้ว) เลข `n` ตรงกับ `TUYA_DEVICE_ID_n`

หากมี Device ID ซ้ำ โปรแกรมจะหยุดพร้อมข้อผิดพลาดตั้งแต่เริ่มต้น ส่วน Device ID ที่ว่างจะถูกข้าม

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
2. แทนที่โค้ดในตัวแก้ไขด้วย `apps_script/Code.gs` (ไม่บังคับ: เปิด *Project Settings → Show "appsscript.json"* แล้ววาง `apps_script/appsscript.json` และตั้ง time zone ของคุณ)
3. **Project Settings → Script properties → Add**: `API_TOKEN` = รหัสลับแบบสุ่มยาว ๆ เช่น `python -c "import secrets; print(secrets.token_urlsafe(32))"`
4. **Deploy → New deployment → Web app**: *Execute as* **Me**, *Who has access* **Anyone** → อนุญาตสิทธิ์ → คัดลอก Web app URL (`.../exec`)
5. ใน `.env` ตั้ง `GOOGLE_APPS_SCRIPT_URL=<url>` และ `GOOGLE_APPS_SCRIPT_TOKEN=<รหัสลับเดียวกัน>`
6. ตั้ง time zone ของสเปรดชีต (**File → Settings**) ให้ตรงกับของคุณ เพราะแท็บ `Report` ใช้ค่านี้กับ `TODAY()` / `NOW()`

หลังแก้ `Code.gs` ให้ใช้ **Deploy → Manage deployments → Edit → New version** URL จะไม่เปลี่ยน

ตอนเริ่มโปรแกรมจะส่งคำขอ `setup` พร้อมรายการอุปกรณ์ (ID + ชื่อ) และค่าเกณฑ์/เวลา **ส่วนกลาง** (`temp_min`, `temp_max`, `hum_limit`, `log_interval`, `repeat_interval`, `offline_after`) ค่าเกณฑ์รายอุปกรณ์จาก `.env` ไม่ถูกส่งไปที่สคริปต์

ความปลอดภัย: ตัว URL อย่างเดียวทำอะไรไม่ได้ ทุกคำขอต้องแนบ token (เทียบแบบ constant-time) ไม่ตรงจะถูกปฏิเสธก่อนแตะชีต ให้ถือทั้งสองค่าเป็นความลับ โปรแกรมจะซ่อน URL ของ deployment ในข้อความ error ค่าในเซลล์ถูกเก็บเป็นข้อความล้วน ชื่อสถานที่อย่าง `=HYPERLINK(...)` จึงไม่ถูกประมวลผลเป็นสูตร

### วิธี B — service account (Sheets API)

1. Google Cloud Console: เปิด **Google Sheets API** → สร้าง **service account** → เพิ่ม **JSON key** → บันทึกเป็น `credentials/service_account.json`
2. แชร์ชีต (**Editor**) ให้ `client_email` ของ service account
3. `pip install "gspread>=6.0"` (ไม่อยู่ใน `requirements.txt`) แล้วตั้ง `GOOGLE_SHEET_ID` (ID หรือ URL เต็ม) ใน `.env`

แท็บและชีต `Report` (หัวตาราง, `From`/`To`, สูตรสรุป) จะถูกสร้างอัตโนมัติเมื่อเชื่อมต่อ ข้อความถูกเขียนโดยนำหน้าด้วย `'` เพื่อไม่ให้ถูกประมวลผลเป็นสูตร หัวตารางและแถวรายอุปกรณ์ของ `Report` (สูงสุด 100 แถว) จะถูกเขียนใหม่ทุกครั้งที่เริ่มโปรแกรม แต่ค่า `From` / `To` ที่คุณแก้ไว้จะไม่ถูกเขียนทับ

### แท็บ (สร้างให้อัตโนมัติ)

| แท็บ | เนื้อหา |
|---|---|
| `Readings` | `Timestamp`, `Location`, `Device ID`, `Temperature (°C)`, `Humidity (%)`, `Status` — บันทึก 1 แถวต่ออุปกรณ์ทุก `LOG_INTERVAL` และบันทึกทันทีเมื่อสถานะของอุปกรณ์นั้นเปลี่ยน `Status` เป็น `OK` หรือรายการคั่นด้วยจุลภาคของ `TEMP LOW` / `TEMP HIGH` / `HUMIDITY HIGH` ระหว่างอุปกรณ์ออฟไลน์ (หลังยืนยันแล้ว) `Status` = `OFFLINE` และค่าอุณหภูมิ/ความชื้นเป็น **ค่าว่าง** |
| `Events` | `Timestamp`, `Location`, `Device ID`, `Event`, `Temperature`, `Humidity`, `Detail` ค่าของ Event: `[NEW] …`, `[ONGOING] …`, `[RECOVERED] …`, `STATUS REPORT`, `DEVICE OFFLINE`, `DEVICE ONLINE` |
| `Report` | สรุปรายสถานที่ (จำนวนตัวอย่าง, ต่ำสุด/สูงสุด/เฉลี่ยของอุณหภูมิและความชื้น, จำนวนครั้งที่แจ้งเตือน, จำนวนครั้งที่ออฟไลน์) ตาม **ช่วงวันเวลา** (แถว OFFLINE ไม่นับในสถิติ): แก้ `From` (`B1`) และ `To` (`B2`) ค่าเริ่มต้นคือวันนี้ 00:00 → ปัจจุบัน |

หมายเหตุเรื่อง `Report` (สูตรของวิธี B): คอลัมน์ *Alerts* นับแถวใน `Events` ที่ชื่อมีคำว่า `TOO` คือทั้งข้อความ `[NEW]` และ `[ONGOING]` (ไม่นับ recovery) ส่วน *Offline Events* นับ `DEVICE OFFLINE`

พฤติกรรมการบันทึก:
- ค่าที่อ่านได้จะถูกจำกัดที่ 1 แถวต่ออุปกรณ์ทุก `LOG_INTERVAL` ยกเว้นการอ่านครั้งแรกของอุปกรณ์และเมื่อสถานะเปลี่ยน (เช่น `OK` → `TEMP HIGH`) จะบันทึกทันที
- ข้อมูลถูกพักในหน่วยความจำและส่งครั้งเดียวต่อรอบการอ่าน (ส่ง readings ก่อน แล้วจึง events) สูงสุด 1000 รายการต่อคำขอ หากเชื่อมต่อ Google ไม่ได้ การตรวจสอบและแจ้งเตือนยังทำงานต่อ โดยเก็บข้อมูลไว้ในหน่วยความจำ (สูงสุด 5000 รายการต่อประเภท เต็มแล้วทิ้งรายการเก่าสุด) และลองใหม่ทุก 60 วินาที ข้อมูลที่ค้างจะหายหากปิดโปรแกรม
- Apps Script: ทุกชุดข้อมูลมี ID และสคริปต์จะข้ามชุดที่เคยเขียนแล้ว (ภายใน 6 ชั่วโมง) การส่งซ้ำหลัง timeout จึงไม่เกิดแถวซ้ำ ส่วนวิธี B อาจเกิดแถวซ้ำในกรณีนี้
- ข้อจำกัดโควตาของ Apps Script (บัญชีฟรี ~20,000 คำขอ web app/วัน, รันได้ ~6 นาที/ครั้ง) การเรียก 1 ครั้งต่อแท็บต่อรอบอยู่ต่ำกว่านี้มาก
- เวลาถูกส่งพร้อม UTC offset (Apps Script) หรือเป็นเวลาท้องถิ่น (วิธี B)
- ความจุ: 1 สเปรดชีตรองรับ 10 ล้านเซลล์ `Readings` ใช้ 6 คอลัมน์ ดังนั้น 10 อุปกรณ์ที่ 300 วินาที ≈ 17,000 เซลล์/วัน (ราว 1.5 ปี)

## ค่าเกณฑ์และช่วงเวลา

แก้ค่าเริ่มต้นได้ที่ `app/config.py` (ค่าเกณฑ์อุณหภูมิ/ความชื้นรายอุปกรณ์ตั้งใน `.env` ได้ด้วย ดูด้านบน):

| ค่า | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `Thresholds.temp_min` | 2.0 °C | อุณหภูมิต่ำสุดที่ยอมรับได้ |
| `Thresholds.temp_max` | 8.0 °C | อุณหภูมิสูงสุดที่ยอมรับได้ |
| `Thresholds.hum_limit` | 80.0 % | ความชื้นสูงสุดที่ยอมรับได้ |
| `Timing.interval` | 60 วินาที | ความถี่ในการอ่านค่าเซ็นเซอร์ |
| `Timing.alert_repeat_interval` | 300 วินาที (5 นาที) | ระยะห่างขั้นต่ำระหว่างข้อความของอุปกรณ์ขณะยังผิดปกติ (แจ้งซ้ำ `[ONGOING]`) |
| `Timing.report_interval` | 21600 วินาที (6 ชม.) | ความถี่ของ `STATUS REPORT` สำหรับอุปกรณ์ที่ค่าอยู่ในเกณฑ์ |
| `Timing.offline_confirm_polls` | 2 | จำนวนรอบที่ออฟไลน์ติดกันก่อนยืนยันว่าอุปกรณ์ออฟไลน์ |
| `Timing.status_interval` | 120 วินาที | ตัวจับเวลาเตือนออฟไลน์ภายในเท่านั้น การเตือนออฟไลน์เป็นแบบเงียบ (ไม่ส่งเข้า LINE/Telegram และไม่บันทึก) จึงไม่มีผลที่มองเห็นได้ |

## พฤติกรรมของระบบ

ข้อความส่งแยกรายอุปกรณ์ แต่ละข้อความเป็น LINE Flex Message และ/หรือข้อความ Telegram ที่มีหัวข้อ, สถานที่, Device ID, อุณหภูมิ, ความชื้น, สถานะการเชื่อมต่อ, รายละเอียด, เวลา และส่วนข้อควรปฏิบัติ

- **แจ้งเตือน `[NEW]`**: ส่งครั้งเดียวเมื่อค่าเกินเกณฑ์ — `TEMPERATURE TOO LOW`, `TEMPERATURE TOO HIGH` หรือ `HUMIDITY TOO HIGH` รายละเอียดแสดงเกณฑ์ เวลาเริ่มต้น และช่วงที่ยอมรับได้ (กรณีอุณหภูมิ)
- **แจ้งซ้ำ `[ONGOING]`**: ขณะค่ายังผิดปกติ จะแจ้งซ้ำทุก `alert_repeat_interval` (5 นาที) พร้อมระยะเวลาที่ผิดปกติและเวลาเริ่มต้น ตัวจับเวลานี้แยกรายอุปกรณ์และใช้ร่วมกันทุกประเภทแจ้งเตือนของอุปกรณ์นั้น และเริ่มนับใหม่ทุกครั้งที่ส่งข้อความแจ้งเตือนของอุปกรณ์นั้น
- **แจ้งกลับสู่ปกติ `[RECOVERED]`**: ส่งครั้งเดียวเมื่อค่ากลับเข้าช่วงที่ยอมรับได้ พร้อมระยะเวลารวมของปัญหา
- **หนึ่งข้อความต่อหนึ่งเหตุการณ์**: หากหลายเงื่อนไขเปลี่ยนในรอบเดียวกัน แต่ละเงื่อนไขจะส่งเป็นข้อความของตัวเอง (ลำดับ: อุณหภูมิต่ำ → อุณหภูมิสูง → ความชื้น)
- **`STATUS REPORT`**: ส่งแยกรายอุปกรณ์ทุก `report_interval` (6 ชม.) **เฉพาะเมื่ออุปกรณ์อยู่ในเกณฑ์ทั้งหมด** (อุปกรณ์ที่ผิดปกติจะได้รับแจ้งเตือนและแจ้งซ้ำแทน) ใช้ตัวจับเวลาของตัวเองซึ่งเริ่มนับเมื่อเปิดโปรแกรม และไม่ถูกกระทบโดยการแจ้งเตือน รายงานแต่ละครั้งถูกบันทึกลงแท็บ `Events` ด้วย
- **การส่งและการลองใหม่**: สถานะแจ้งเตือน ตัวจับเวลา และ `Events` log จะอัปเดตก็ต่อเมื่ออย่างน้อย 1 ช่องทางที่เปิดใช้งานตอบรับสำเร็จ (LINE HTTP 200 / Telegram `ok: true`) หากส่งไม่สำเร็จจะลองใหม่ในรอบถัดไป เมื่อเปิดทั้งสองช่องทาง ถือว่าส่งสำเร็จหากช่องทางใดช่องทางหนึ่งรับ และทุกช่องทางจะได้รับข้อความเสมอ
- **การจัดการออฟไลน์ / ออนไลน์ (ไม่ส่งแจ้งเตือนเข้า LINE และ Telegram)**: ทุกรอบจะตรวจสถานะออนไลน์ของอุปกรณ์ก่อน เมื่ออุปกรณ์ออฟไลน์ Cloud จะยังคืนค่า **ที่แคชไว้ล่าสุด** ระบบจึง **ไม่นำมาประเมิน แสดง หรือบันทึก** เมื่อออฟไลน์ติดกันครบ `offline_confirm_polls` รอบ ระบบจะยืนยันว่าอุปกรณ์ออฟไลน์ (และกลับเป็นออนไลน์เมื่อเชื่อมต่อใหม่) **โดยไม่มีการส่งข้อความ `DEVICE STATUS` (ON/OFF) หรือข้อความเตือนออฟไลน์ซ้ำตามรอบเข้า LINE หรือ Telegram** — การเปลี่ยนสถานะการเชื่อมต่อจะบันทึกเฉพาะลง Google Sheets (event `DEVICE OFFLINE` / `DEVICE ONLINE` และแถว `OFFLINE` ที่ค่าว่างในแท็บ `Readings`) การอ่านครั้งแรกของอุปกรณ์ที่ออนไลน์อยู่จะไม่ถูกบันทึกเป็น event
- **เมื่อรีสตาร์ต**: latch และตัวจับเวลาอยู่ในหน่วยความจำเท่านั้น หลังรีสตาร์ต อุปกรณ์ที่ยังผิดปกติจะถูกแจ้งเป็น `[NEW]` อีกครั้ง และตัวจับเวลารายงานสถานะเริ่มนับใหม่
- **ลำดับการอ่าน**: แต่ละรอบจะอ่านอุปกรณ์ที่ออนไลน์อยู่ (หรือยังไม่เคยอ่าน) ก่อน และอ่านตัวที่ออฟไลน์อยู่ท้ายสุด ตัวที่ช้าหรือออฟไลน์จึงไม่หน่วงตัวอื่น
- **การจัดการข้อผิดพลาด**: อุปกรณ์ตัวใดอ่านค่าไม่ได้ ไม่กระทบการตรวจสอบตัวอื่น ข้อผิดพลาดของ Tuya API ทุกชนิดจะทำให้เชื่อมต่อใหม่และลองคำขอนั้นซ้ำ 1 ครั้ง หากอ่านอุปกรณ์ไม่ได้เลยติดกัน 3 รอบจะเชื่อมต่อใหม่ และข้อผิดพลาดที่ไม่คาดคิดในลูปก็จะทำให้เชื่อมต่อใหม่เช่นกัน
- **ข้อผิดพลาดของการบันทึก** (Apps Script / Sheets) ไม่ขัดจังหวะการตรวจสอบ
- **ส่วนข้อควรปฏิบัติ**: ทุกข้อความมีส่วน **📋 ข้อควรปฏิบัติ** ต่อท้าย ปัจจุบันเป็นข้อความ `[DEMO]` placeholder — แก้ `PRECAUTION_LINES` ใน `app/line_notifier.py` เป็นขั้นตอนจริงของสถานที่ก่อนใช้งานจริง Telegram ใช้บรรทัดชุดเดียวกัน
- **รูปแบบ Telegram**: สีหัวข้อของ LINE ถูกแปลงเป็นอีโมจิสถานะ (🔵 ต่ำ, 🔴 สูง, 🟠 ความชื้น, 🟢 ปกติ/กลับสู่ปกติ, ⚫ อื่น ๆ) ข้อความเป็น HTML จำกัด 4096 ตัวอักษร (รายละเอียดไม่เกิน 2000) เมื่อได้ HTTP 429 ระบบจะรอไม่เกิน 10 วินาทีแล้วลองใหม่ 1 ครั้ง หากต้องรอนานกว่านั้นจะปล่อยให้รอบถัดไปลองใหม่ Bot token จะถูกซ่อนในข้อความ error
- **ข้อความใน console**: 1 บรรทัดต่ออุปกรณ์ต่อรอบ — `เวลา | ชื่อ | ONLINE | Temperature | Humidity` หรือ `OFFLINE since …` (แสดง `confirming n/N` จนกว่าจะยืนยัน) และมีอีกบรรทัดทุกครั้งที่ส่งข้อความแจ้งเตือน
- **ข้อมูลจาก Tuya**: สถานะออนไลน์อ่านจาก `GET /v1.0/iot-03/devices/{id}` (ฟิลด์ `online`) ค่าเซ็นเซอร์อ่านจาก `status` ในผลลัพธ์นั้นถ้ามี ไม่เช่นนั้นเรียก `/status`: `va_temperature` / `va_humidity` หารด้วย 10 ใช้ Tuya API 1–2 ครั้งต่ออุปกรณ์ต่อรอบ ควรตรวจโควตาของแพ็กเกจ Tuya หรือเพิ่ม `Timing.interval`
- หากอ่านสถานะออนไลน์ไม่ได้ (API ผิดพลาด / ไม่มีสิทธิ์) จะข้ามอุปกรณ์นั้นในรอบนั้น และไม่รายงานหรือบันทึกอะไร

## แก้ปัญหาเบื้องต้น

| อาการ | สิ่งที่ต้องตรวจ |
|---|---|
| `Configuration error: Missing .env settings` | กรอกค่าที่จำเป็นใน `.env` ให้ครบ |
| `Missing .env settings for LINE / Telegram: …` | ช่องทางหนึ่งตั้งค่าไม่ครบคู่ ให้ตั้งทั้งคู่หรือไม่ตั้งเลย |
| `No notification channel configured` | ตั้งค่า LINE และ/หรือ Telegram |
| `No Tuya devices configured` / `Duplicate Tuya Device ID` | ตั้ง `TUYA_DEVICE_ID_n` อย่างน้อย 1 ตัว และแต่ละ ID ต้องไม่ซ้ำ |
| `TUYA_… must be a number` / `must be lower than` | ตัวแปรเกณฑ์รายอุปกรณ์: ต้องเป็นตัวเลข, min ต่ำกว่า max, ความชื้น 0–100 |
| `Tuya API Error` | Access ID/Secret, endpoint ตรงกับภูมิภาค, อุปกรณ์ผูกกับโปรเจกต์ Cloud แล้ว |
| `Attempting to reconnect to Tuya Cloud…` / `Tuya reconnect failed` | เครือข่ายหรือข้อมูลรับรอง โปรแกรมจะพยายามต่อไป |
| `No devices readable (failure n/3)` | เครือข่ายหรือ Tuya ขัดข้อง จะเชื่อมต่อใหม่เมื่อครบ 3 |
| `LINE Error ... 401/403` | Channel Access Token ถูกต้อง และบอทอยู่ในกลุ่มแล้ว |
| `Telegram Error ... 401` | Bot token ไม่ถูกต้อง |
| `Telegram Error ... 400/403` | Chat ID ผิด หรือบอทไม่ได้อยู่ในแชท/ไม่มีสิทธิ์ส่งข้อความ |
| `Telegram Error ... 429` | ติด rate limit จะลองใหม่ในรอบถัดไปเมื่อต้องรอนานกว่า 10 วินาที |
| `Apps Script ... unauthorized` | `GOOGLE_APPS_SCRIPT_TOKEN` ต้องตรงกับ Script property `API_TOKEN` |
| `Response is not JSON` | Deploy Web App ใหม่: Execute as **Me**, สิทธิ์เข้าถึง **Anyone** และใช้ URL ที่ลงท้าย `/exec` |
| `GOOGLE_APPS_SCRIPT_URL must be the Web App URL` | URL ต้องขึ้นต้นด้วย `https://script.google.com/` |
| `Google Sheets unavailable` | (วิธี B) เปิด Sheets API แล้ว, แชร์ชีตให้ `client_email` เป็น Editor, `GOOGLE_SHEET_ID` และ path ของ JSON ถูกต้อง, ติดตั้ง `gspread` แล้ว |
| `Google service account file not found` | ตรวจ `GOOGLE_SERVICE_ACCOUNT_FILE` |
| `… unavailable (monitoring continues, retry in 60s)` / `write failed (will retry)` | ระบบบันทึกขัดข้อง ข้อมูลถูกพักไว้และจะลองใหม่ |
| `buffer full: dropping oldest …` | ระบบบันทึกล่มนานเกินไป (5000 รายการต่อประเภท) |
| `Sensor data is incomplete` | data point code ไม่ตรงกับ `va_temperature` / `va_humidity` |
| `Online status missing in device info` / `Unable to read device` | โปรเจกต์ Cloud ต้องได้รับสิทธิ์ API *Device Management* (error `1106` = ไม่มีสิทธิ์) ตรวจ Device ID และ data center |

## การต่อยอด

- เพิ่มค่าที่อ่านจากเซ็นเซอร์: เพิ่มการแปลงค่าใน `tuya_client.py` และเพิ่มฟิลด์ใน `Reading`
- เพิ่มช่องทางแจ้งเตือนใหม่: สร้างคลาส notifier ข้าง `line_notifier.py` ที่มีเมธอด `send_flex(...) -> bool` (ดู `notifier.py`) แล้วเพิ่มเข้าลิสต์ `channels` ใน `monitor.run()` โดย `MultiNotifier` จะส่งข้อความไปยังช่องทางนั้นด้วย
- เพิ่มคอลัมน์บันทึกใหม่: แก้ตัวสร้างแถวใน `apps_script_logger.py` และ `sheets_logger.py`, `SCHEMA` ใน `apps_script/Code.gs` และสูตรใน `Report` หากจำเป็น
- เพิ่มกฎแจ้งเตือนใหม่: เพิ่ม latch (และเวลาเริ่มต้น) ใน `DeviceState` และบล็อกตรรกะใน `alerts.py`
- อัปเดตข้อควรปฏิบัติ: แทนที่ `PRECAUTION_LINES` ใน `line_notifier.py` ด้วยขั้นตอนที่เหมาะสมกับสถานที่ของคุณ
- ข้อความแจ้งสถานะการเชื่อมต่อ: มี `LineNotifier.send_connectivity()` / `build_connectivity_flex()` อยู่แต่ไม่ได้ใช้ เพราะออกแบบให้การแจ้งสถานะการเชื่อมต่อเป็นแบบเงียบ