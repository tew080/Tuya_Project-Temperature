# Tuya T307 Monitor → LINE / Telegram

โปรแกรมอ่านค่าอุณหภูมิ/ความชื้นจากเซ็นเซอร์ Tuya T307 ผ่าน Tuya Cloud
แล้วส่งแจ้งเตือนผิดปกติ แจ้งเตือนกลับสู่ปกติ และรายงานสถานะตามรอบ
เข้ากลุ่ม LINE ในรูปแบบ Flex Message พร้อมบันทึกข้อมูลทุกค่าที่อ่านได้
(วันที่/เวลา, สถานที่, ค่าที่วัดได้, สถานะ) ลง Google Sheets
รองรับสูงสุด 10 อุปกรณ์ โดยแต่ละตัวมีสถานะแจ้งเตือนแยกกัน

🇬🇧 English version: [README.md](README.md)

## โครงสร้างโปรเจกต์

```
tuya_monitor/
├── main.py              # จุดเริ่มต้น (python main.py)
├── requirements.txt
├── .env.example         # คัดลอกเป็น .env แล้วกรอกค่า
├── .gitignore
├── apps_script/
│   ├── Code.gs          # วางในตัวแก้ไข Apps Script ของชีต
│   └── appsscript.json  # manifest (time zone, สิทธิ์ Web App)
├── credentials/         # ไฟล์ JSON service account สำหรับวิธี B (ไม่ขึ้น git)
├── README.md
├── README.th.md
└── app/
    ├── __init__.py
    ├── config.py        # โหลด/ตรวจ .env, ค่าเกณฑ์, ช่วงเวลา, รายการอุปกรณ์
    ├── models.py        # Device, Reading, DeviceState
    ├── tuya_client.py   # เชื่อมต่อ Tuya Cloud + read_sensor (รีเฟรช token เมื่อได้ code 1010)
    ├── line_notifier.py # สร้าง Flex Message + ส่ง LINE push
    ├── telegram_notifier.py # สร้างข้อความเนื้อหาเดียวกันเป็น HTML + ส่ง Telegram sendMessage
    ├── notifier.py      # Notifier interface + MultiNotifier (ส่งทุกช่องทางพร้อมกัน)
    ├── alerts.py        # ตรรกะแจ้งเตือน/กลับสู่ปกติ + รายงานสถานะตามรอบ
    ├── data_logger.py   # buffer, จำกัดความถี่, retry, ชุดข้อมูลแบบไม่ซ้ำ (ใช้ร่วม)
    ├── apps_script_logger.py # แบบ A: Apps Script Web App
    ├── sheets_logger.py # แบบ B: Sheets API + service account
    └── monitor.py       # ลูปอ่านค่าเซ็นเซอร์
```

ลำดับการทำงาน: `main.py` → `config.load_settings()` → `monitor.run()` →
`TuyaClient.read_sensor()` → `alerts.process_device()` → `LineNotifier.send_flex()`

## การติดตั้งและรัน

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # แล้วแก้ไข .env
python main.py
```

หยุดโปรแกรมด้วย `Ctrl+C`

## การตั้งค่า (.env)

| ตัวแปร | จำเป็น | คำอธิบาย |
|---|---|---|
| `TUYA_ACCESS_ID` | ✅ | Access ID จาก Tuya IoT Platform |
| `TUYA_ACCESS_SECRET` | ✅ | Access Secret จาก Tuya IoT Platform |
| `TUYA_API_ENDPOINT` | ✅ | เช่น `https://openapi.tuyaus.com` (เลือกตาม data center ของโปรเจกต์) |
| `LINE_CHANNEL_ACCESS_TOKEN` | ⚠️ | Channel Access Token ของ LINE Bot (ตั้งคู่กับ `LINE_GROUP_ID`) |
| `LINE_GROUP_ID` | ⚠️ | Group ID ของกลุ่ม LINE ปลายทาง |
| `TELEGRAM_BOT_TOKEN` | ⚠️ | Bot token จาก @BotFather (ตั้งคู่กับ `TELEGRAM_CHAT_ID`) |
| `TELEGRAM_CHAT_ID` | ⚠️ | ID ของแชท/กลุ่ม/ช่องปลายทาง (กลุ่มเป็นเลขติดลบ เช่น `-1001234567890`) หรือ `@channelname` |
| `TELEGRAM_MESSAGE_THREAD_ID` | – | ไม่บังคับ: ID ของหัวข้อ (Topic) เมื่อปลายทางเป็นกลุ่มแบบ Forum |

⚠️ ต้องตั้งค่าอย่างน้อย 1 ช่องทางให้ครบ (LINE และ/หรือ Telegram) เปิดพร้อมกันได้ ถ้าตั้งค่าช่องทางใดไม่ครบคู่จะเกิด error

**ตั้งค่า Telegram:** สร้างบอทด้วย @BotFather เพิ่มบอทเข้ากลุ่ม (และอนุญาตให้ส่งข้อความ) พิมพ์ข้อความอะไรก็ได้ในกลุ่ม แล้วเปิด `https://api.telegram.org/bot<TOKEN>/getUpdates` เพื่ออ่านค่า `chat.id`
| `TUYA_DEVICE_ID_1` … `_10` | อย่างน้อย 1 ตัว | Device ID ของอุปกรณ์ (ใช้ `TUYA_DEVICE_ID` แบบเดิมสำหรับตัวที่ 1 ได้) |
| `TUYA_DEVICE_NAME_1` … `_10` | ไม่บังคับ | ชื่อที่แสดง / สถานที่ (ตัวที่ 1 รองรับ `TUYA_DEVICE_NAME` / `LOCATION_NAME` ด้วย) |
| `GOOGLE_APPS_SCRIPT_URL` | ไม่บังคับ | Apps Script Web App URL (วิธี A) ใส่แล้วเปิดการบันทึก |
| `GOOGLE_APPS_SCRIPT_TOKEN` | ต้องใส่คู่กับ URL | ต้องตรงกับ Script property `API_TOKEN` |
| `GOOGLE_SHEET_ID` | ไม่บังคับ | วิธี B: Spreadsheet ID หรือ URL เต็ม |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | ไม่บังคับ | วิธี B: path ของไฟล์ JSON (ค่าเริ่มต้น `credentials/service_account.json`) |
| `LOG_INTERVAL` | ไม่บังคับ | ความถี่บันทึกค่าปกติต่ออุปกรณ์ (วินาที, ค่าเริ่มต้น `300`) |

หากมี Device ID ซ้ำ โปรแกรมจะหยุดพร้อมข้อผิดพลาดตั้งแต่เริ่มต้น

## การบันทึกข้อมูลลง Google Sheets

มี 2 วิธีเขียนลงชีต เลือกอย่างใดอย่างหนึ่ง หากตั้งค่าทั้งคู่ ระบบจะใช้ Apps Script

### วิธี A — Apps Script (แนะนำ ไม่ต้องใช้ service account)

1. สร้าง Google Sheet → **Extensions → Apps Script**
2. แทนที่โค้ดในตัวแก้ไขด้วย [`apps_script/Code.gs`](apps_script/Code.gs) (ไม่บังคับ: เปิด *Project Settings → Show "appsscript.json"* แล้ววาง [`apps_script/appsscript.json`](apps_script/appsscript.json) และตั้ง time zone ของคุณ)
3. **Project Settings → Script properties → Add**: `API_TOKEN` = รหัสลับแบบสุ่มยาว ๆ เช่น `python -c "import secrets; print(secrets.token_urlsafe(32))"`
4. **Deploy → New deployment → Web app**: *Execute as* **Me**, *Who has access* **Anyone** → อนุญาตสิทธิ์ → คัดลอก Web app URL (`.../exec`)
5. ใน `.env` ตั้ง `GOOGLE_APPS_SCRIPT_URL=<url>` และ `GOOGLE_APPS_SCRIPT_TOKEN=<รหัสลับเดียวกัน>`
6. ตั้ง time zone ของสเปรดชีต (**File → Settings**) ให้ตรงกับของคุณ เพราะแท็บ `Report` ใช้ค่านี้กับ `TODAY()` / `NOW()`

หลังแก้ `Code.gs` ให้ใช้ **Deploy → Manage deployments → Edit → New version** URL จะไม่เปลี่ยน

ความปลอดภัย: ตัว URL อย่างเดียวทำอะไรไม่ได้ ทุกคำขอต้องแนบ token (เทียบแบบ constant-time) ไม่ตรงจะถูกปฏิเสธก่อนแตะชีต ให้ถือทั้งสองค่าเป็นความลับ ค่าในเซลล์ถูกเก็บเป็นข้อความล้วน ชื่อสถานที่อย่าง `=HYPERLINK(...)` จึงไม่ถูกประมวลผลเป็นสูตร

### วิธี B — service account (Sheets API)

1. Google Cloud Console: เปิด **Google Sheets API** → สร้าง **service account** → เพิ่ม **JSON key** → บันทึกเป็น `credentials/service_account.json`
2. แชร์ชีต (**Editor**) ให้ `client_email` ของ service account
3. `pip install gspread>=6.0` แล้วตั้ง `GOOGLE_SHEET_ID` (ID หรือ URL เต็ม) ใน `.env`

### แท็บ (สร้างให้อัตโนมัติ)

| แท็บ | เนื้อหา |
|---|---|
| `Readings` | `Timestamp`, `Location`, `Device ID`, `Temperature (°C)`, `Humidity (%)`, `Status` — บันทึก 1 แถวต่ออุปกรณ์ทุก `LOG_INTERVAL` และบันทึกทันทีเมื่อสถานะเปลี่ยน (เช่น `OK` → `TEMP HIGH`) ระหว่างอุปกรณ์ออฟไลน์ `Status` = `OFFLINE` และค่าอุณหภูมิ/ความชื้นเป็น **ค่าว่าง** |
| `Events` | การแจ้งเตือน การกลับสู่ปกติ และการเปลี่ยนสถานะการเชื่อมต่อ (`DEVICE OFFLINE` / `DEVICE ONLINE`): `Timestamp`, `Location`, `Device ID`, `Event`, `Temperature`, `Humidity`, `Detail` |
| `Report` | สรุปรายสถานที่ (จำนวนตัวอย่าง, ต่ำสุด/สูงสุด/เฉลี่ยของอุณหภูมิและความชื้น, จำนวนครั้งที่แจ้งเตือน, จำนวนครั้งที่ออฟไลน์) ตาม **ช่วงวันเวลา** (แถว OFFLINE ไม่นับในสถิติ): แก้ `From` (`B1`) และ `To` (`B2`) ค่าเริ่มต้นคือวันนี้ 00:00 → ปัจจุบัน |

หมายเหตุ:
- ข้อมูลถูกพักในหน่วยความจำและส่งครั้งเดียวต่อรอบการอ่าน หากเชื่อมต่อ Google ไม่ได้ การตรวจสอบและแจ้งเตือน LINE ยังทำงานต่อ โดยเก็บข้อมูลไว้สูงสุด 5000 รายการต่อแท็บ และลองใหม่ทุก 60 วินาที
- Apps Script: ทุกชุดข้อมูลมี ID และสคริปต์จะข้ามชุดที่เคยเขียนแล้ว (ภายใน 6 ชั่วโมง) การส่งซ้ำหลัง timeout จึงไม่เกิดแถวซ้ำ ส่วนวิธี B อาจเกิดแถวซ้ำในกรณีนี้
- ข้อจำกัดโควตาของ Apps Script (บัญชีฟรี ~20,000 คำขอ web app/วัน, รันได้ ~6 นาที/ครั้ง) การเรียก 1 ครั้งต่อแท็บต่อรอบอยู่ต่ำกว่านี้มาก
- เวลาถูกส่งพร้อม UTC offset (Apps Script) หรือเป็นเวลาท้องถิ่น (วิธี B)
- ความจุ: 1 สเปรดชีตรองรับ 10 ล้านเซลล์ `Readings` ใช้ 6 คอลัมน์ ดังนั้น 10 อุปกรณ์ที่ 300 วินาที ≈ 17,000 เซลล์/วัน (ราว 1.5 ปี)

## ค่าเกณฑ์และช่วงเวลา

แก้ค่าเริ่มต้นได้ที่ `app/config.py`:

| ค่า | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `Thresholds.temp_min` | 2.0 °C | อุณหภูมิต่ำสุดที่ยอมรับได้ |
| `Thresholds.temp_max` | 8.0 °C | อุณหภูมิสูงสุดที่ยอมรับได้ |
| `Thresholds.hum_limit` | 80.0 % | ความชื้นสูงสุดที่ยอมรับได้ |
| `Timing.interval` | 60 วินาที | ความถี่ในการอ่านค่าเซ็นเซอร์ |
| `Timing.status_interval` | 120 วินาที | ความถี่รายงานสถานะ (production: `6 * 60 * 60`) |
| `Timing.offline_confirm_polls` | 2 | จำนวนรอบที่ออฟไลน์ติดกันก่อนยืนยันสถานะ `DEVICE OFFLINE` |

## พฤติกรรมของระบบ

- **แจ้งเตือน**: ส่งครั้งเดียวเมื่อค่าเกินเกณฑ์ (อุณหภูมิต่ำ, อุณหภูมิสูง, ความชื้นสูง)
- **กลับสู่ปกติ**: ส่งครั้งเดียวเมื่อค่ากลับเข้าช่วงที่ยอมรับได้
- **รายงานสถานะ**: ส่งแยกรายอุปกรณ์ทุก `status_interval` แม้ค่าจะผิดปกติอยู่
- **หนึ่งข้อความต่อรอบ (อุณหภูมิ / ความชื้น)**: เมื่อถึงรอบรายงานสถานะพร้อมกับการแจ้งเตือน/กลับสู่ปกติ ระบบจะส่งเป็น `TEMPERATURE STATUS REPORT` ข้อความเดียว บรรทัดแรกคือสถานะปัจจุบัน และรายการที่เปลี่ยนในรอบนั้นแสดงต่อท้ายเป็น `- ...` สถานะแจ้งเตือนและ Events log จะอัปเดตหลัง LINE รับข้อความนั้นสำเร็จเท่านั้น หากส่งไม่สำเร็จจะลองใหม่ ส่วนรอบที่ไม่มีรายงาน แต่ละการเปลี่ยนแปลงยังส่งเป็นข้อความแยกเหมือนเดิม
- **การจัดการออฟไลน์ / ออนไลน์ (ไม่ส่งแจ้งเตือนเข้า LINE)**: ทุกรอบจะตรวจสถานะออนไลน์ของอุปกรณ์ก่อน เมื่ออุปกรณ์ออฟไลน์ Cloud จะยังคืนค่า **ที่แคชไว้ล่าสุด** ระบบจึง **ไม่นำมาประเมิน แสดง หรือบันทึก** เมื่อออฟไลน์ติดกันครบ `offline_confirm_polls` รอบ ระบบจะเปลี่ยนสถานะภายในเป็นออฟไลน์ (และกลับเป็นออนไลน์เมื่อเชื่อมต่อใหม่) **โดยไม่มีการส่งข้อความแจ้งเตือน `DEVICE STATUS` (ON/OFF) หรือข้อความเตือนออฟไลน์ซ้ำตามรอบเข้า LINE** — การเปลี่ยนสถานะการเชื่อมต่อจะบันทึกเฉพาะลง Google Sheets เท่านั้น
- **ลำดับการอ่าน**: แต่ละรอบจะอ่านอุปกรณ์ที่ออนไลน์อยู่ (หรือยังไม่เคยอ่าน) ก่อน และอ่านตัวที่ออฟไลน์อยู่ท้ายสุด ตัวที่ช้าหรือออฟไลน์จึงไม่หน่วงตัวอื่น
- **ส่วนข้อควรปฏิบัติ**: Flex Message ทุกประเภท (แจ้งเตือนและรายงานสถานะอุณหภูมิ) มีส่วน **📋 ข้อควรปฏิบัติ** ต่อท้าย ปัจจุบันเป็นข้อความ `[DEMO]` placeholder — เปลี่ยนบรรทัดเหล่านั้นใน `line_notifier.py` → `build_flex_message` เป็นขั้นตอนจริงของสถานที่ก่อนใช้งานจริง
- สถานะแจ้งเตือนจะเปลี่ยนก็ต่อเมื่ออย่างน้อย 1 ช่องทางที่เปิดใช้งานตอบรับสำเร็จ (LINE HTTP 200 / Telegram `ok: true`) หากส่งไม่สำเร็จจะลองใหม่ในรอบถัดไป Telegram ได้รับข้อความชุดเดียวกับ LINE ทุกประการ (การเปลี่ยนสถานะการเชื่อมต่อไม่ส่งทั้งสองช่องทาง)
- อุปกรณ์ตัวใดอ่านค่าไม่ได้ จะไม่กระทบการตรวจสอบตัวอื่น
- เมื่อ Tuya ตอบ code `1010` (token ไม่ถูกต้อง) ระบบจะเชื่อมต่อใหม่และลองอ่านซ้ำ 1 ครั้ง
- ข้อผิดพลาดของการบันทึก (Apps Script / Sheets) ไม่ขัดจังหวะการตรวจสอบ (ดูด้านบน)
- สถานะออนไลน์อ่านจาก `GET /v1.0/iot-03/devices/{id}` (ฟิลด์ `online`) ค่าเซ็นเซอร์อ่านจาก `status` ในผลลัพธ์นั้นถ้ามี ไม่เช่นนั้นเรียก `/status`: `va_temperature` / `va_humidity` หารด้วย 10 ใช้ Tuya API 1–2 ครั้งต่ออุปกรณ์ต่อรอบ ควรตรวจโควตาของแพ็กเกจ Tuya หรือเพิ่ม `Timing.interval`
- หากอ่านสถานะออนไลน์ไม่ได้ (API ผิดพลาด / ไม่มีสิทธิ์) จะข้ามอุปกรณ์นั้นในรอบนั้น และไม่รายงานหรือบันทึกอะไร

## แก้ปัญหาเบื้องต้น

| อาการ | สิ่งที่ต้องตรวจ |
|---|---|
| `Configuration error: Missing .env settings` | กรอกค่าที่จำเป็นใน `.env` ให้ครบ |
| `Tuya API Error` | Access ID/Secret, endpoint ตรงกับภูมิภาค, อุปกรณ์ผูกกับโปรเจกต์ Cloud แล้ว |
| `Telegram Error ... 401` | Bot token ไม่ถูกต้อง |
| `Telegram Error ... 400/403` | Chat ID ผิด หรือบอทไม่ได้อยู่ในแชท/ไม่มีสิทธิ์ส่งข้อความ |
| `LINE Error ... 401/403` | Channel Access Token ถูกต้อง และบอทอยู่ในกลุ่มแล้ว |
| `Apps Script ... unauthorized` | `GOOGLE_APPS_SCRIPT_TOKEN` ต้องตรงกับ Script property `API_TOKEN` |
| `Response is not JSON` | Deploy Web App ใหม่: Execute as **Me**, สิทธิ์เข้าถึง **Anyone** และใช้ URL ที่ลงท้าย `/exec` |
| `Google Sheets unavailable` | (วิธี B) เปิด Sheets API แล้ว, แชร์ชีตให้ `client_email` เป็น Editor, `GOOGLE_SHEET_ID` และ path ของ JSON ถูกต้อง |
| `Sensor data is incomplete` | data point code ไม่ตรงกับ `va_temperature` / `va_humidity` |
| `Online status missing in device info` / `Unable to read device` | โปรเจกต์ Cloud ต้องได้รับสิทธิ์ API *Device Management* (error `1106` = ไม่มีสิทธิ์) ตรวจ Device ID และ data center |

## การต่อยอด

- เพิ่มค่าที่อ่านจากเซ็นเซอร์: เพิ่มการแปลงค่าใน `tuya_client.py` และเพิ่มฟิลด์ใน `Reading`
- เพิ่มช่องทางแจ้งเตือนใหม่: สร้างคลาส notifier ข้าง `line_notifier.py` แล้วส่งเข้า `process_device`
- เพิ่มคอลัมน์บันทึกใหม่: แก้ตัวสร้างแถวใน `apps_script_logger.py` และ `sheets_logger.py`, `SCHEMA` ใน `apps_script/Code.gs` และสูตรใน `Report` หากจำเป็น
- เพิ่มกฎแจ้งเตือนใหม่: เพิ่ม latch ใน `DeviceState` และบล็อกตรรกะใน `alerts.py`
- อัปเดตข้อควรปฏิบัติ: แทนที่บรรทัด `[DEMO]` placeholder ใน `build_flex_message` ใน `line_notifier.py` ด้วยขั้นตอนที่เหมาะสมสำหรับแต่ละเงื่อนไขการแจ้งเตือน
