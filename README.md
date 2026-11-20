# Tuya T307 Monitor → LINE / Telegram

Polls Tuya T307 temperature/humidity sensors through Tuya Cloud, pushes
alerts, recovery notices and periodic status reports to a LINE group (Flex Messages)
and/or a Telegram chat (same content and layout),
and logs every reading (date/time, location, values, status) to Google Sheets.
Supports up to 10 devices, each with independent alert state.

🇹🇭 Thai version: [README.th.md](README.th.md)

## Project structure

```
tuya_monitor/
├── main.py              # Entry point (python main.py)
├── requirements.txt
├── .env.example         # Copy to .env and fill in
├── .gitignore
├── apps_script/
│   ├── Code.gs          # Paste into the Sheet's Apps Script editor
│   └── appsscript.json  # Manifest (time zone, Web App access)
├── credentials/         # Service-account JSON for Option B (git-ignored)
├── README.md
├── README.th.md
└── app/
    ├── __init__.py
    ├── config.py        # .env loading/validation, thresholds, timing, device list
    ├── models.py        # Device, Reading, DeviceState
    ├── tuya_client.py   # Tuya Cloud connect + read_sensor (token refresh on code 1010)
    ├── line_notifier.py # Flex Message builder + LINE push
    ├── telegram_notifier.py # Same message as HTML text + Telegram sendMessage
    ├── notifier.py      # Notifier interface + MultiNotifier (fan-out to all channels)
    ├── alerts.py        # Alert/recovery logic + periodic status report
    ├── data_logger.py   # Buffering, throttling, retry, idempotent batches (shared)
    ├── apps_script_logger.py # Backend A: Apps Script Web App
    ├── sheets_logger.py # Backend B: Sheets API + service account
    └── monitor.py       # Polling loop
```

Call flow: `main.py` → `config.load_settings()` → `monitor.run()` →
`TuyaClient.read_sensor()` → `alerts.process_device()` → `LineNotifier.send_flex()`

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then edit .env
python main.py
```

Stop with `Ctrl+C`.

## Configuration (.env)

| Key | Required | Description |
|---|---|---|
| `TUYA_ACCESS_ID` | ✅ | Access ID from Tuya IoT Platform |
| `TUYA_ACCESS_SECRET` | ✅ | Access Secret from Tuya IoT Platform |
| `TUYA_API_ENDPOINT` | ✅ | e.g. `https://openapi.tuyaus.com` (use the data center of your project) |
| `LINE_CHANNEL_ACCESS_TOKEN` | ⚠️ | LINE Bot channel access token (set together with `LINE_GROUP_ID`) |
| `LINE_GROUP_ID` | ⚠️ | Target LINE group ID |
| `TELEGRAM_BOT_TOKEN` | ⚠️ | Bot token from @BotFather (set together with `TELEGRAM_CHAT_ID`) |
| `TELEGRAM_CHAT_ID` | ⚠️ | Target chat/group/channel ID (groups are negative, e.g. `-1001234567890`) or `@channelname` |
| `TELEGRAM_MESSAGE_THREAD_ID` | – | Optional topic ID when the target is a forum group |

⚠️ At least one complete channel (LINE and/or Telegram) is required; both can be enabled at once. A channel with only one of its two keys set is a configuration error.

**Telegram setup:** create a bot with @BotFather, add it to the group (and allow it to post), send any message in the group, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` to read `chat.id`.
| `TUYA_DEVICE_ID_1` … `_10` | ≥1 device | Device IDs. `TUYA_DEVICE_ID` (legacy) also works for device 1 |
| `TUYA_DEVICE_NAME_1` … `_10` | optional | Display name / location (device 1 also accepts `TUYA_DEVICE_NAME` / `LOCATION_NAME`) |
| `GOOGLE_APPS_SCRIPT_URL` | optional | Apps Script Web App URL (Option A). Enables logging |
| `GOOGLE_APPS_SCRIPT_TOKEN` | with the URL | Must equal the script property `API_TOKEN` |
| `GOOGLE_SHEET_ID` | optional | Option B: spreadsheet ID or full URL |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | optional | Option B: JSON path (default `credentials/service_account.json`) |
| `LOG_INTERVAL` | optional | Seconds between routine reading rows per device (default `300`) |

Duplicate device IDs are rejected at startup.

## Google Sheets logging

Two ways to write to a sheet; pick one. If both are configured, Apps Script is used.

### Option A — Apps Script (recommended, no service account)

1. Create a Google Sheet → **Extensions → Apps Script**.
2. Replace the editor content with [`apps_script/Code.gs`](apps_script/Code.gs). Optional: enable *Project Settings → Show "appsscript.json"* and paste [`apps_script/appsscript.json`](apps_script/appsscript.json) (set your time zone).
3. **Project Settings → Script properties → Add**: `API_TOKEN` = a long random secret, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
4. **Deploy → New deployment → Web app**: *Execute as* **Me**, *Who has access* **Anyone** → authorize → copy the Web app URL (`.../exec`).
5. In `.env`: `GOOGLE_APPS_SCRIPT_URL=<url>` and `GOOGLE_APPS_SCRIPT_TOKEN=<same secret>`.
6. Set the spreadsheet time zone (**File → Settings**) to match yours: `Report` uses it for `TODAY()` / `NOW()`.

After editing `Code.gs`, use **Deploy → Manage deployments → Edit → New version**; the URL stays the same.

Security: the URL alone does nothing — every request must carry the token (checked in constant time) or it is rejected before touching the sheet. Treat both values as secrets. Cell values are stored as plain text, so a location name like `=HYPERLINK(...)` is never evaluated.

### Option B — service account (Sheets API)

1. Google Cloud Console: enable **Google Sheets API** → create a **service account** → add a **JSON key** → save as `credentials/service_account.json`.
2. Share the sheet (**Editor**) with the service account's `client_email`.
3. `pip install gspread>=6.0`, then set `GOOGLE_SHEET_ID` (ID or full URL) in `.env`.

### Tabs (created automatically)

| Tab | Content |
|---|---|
| `Readings` | `Timestamp`, `Location`, `Device ID`, `Temperature (°C)`, `Humidity (%)`, `Status` — one row per device every `LOG_INTERVAL`, plus an immediate row whenever the status changes (e.g. `OK` → `TEMP HIGH`). While a device is offline the row has `Status` = `OFFLINE` and **blank** values |
| `Events` | Alerts, recoveries and connectivity changes (`DEVICE OFFLINE` / `DEVICE ONLINE`): `Timestamp`, `Location`, `Device ID`, `Event`, `Temperature`, `Humidity`, `Detail` |
| `Report` | Per-location summary (samples, min/max/avg temperature and humidity, alert count, offline events) for a **date-time range** (offline rows are excluded from the statistics): edit `From` (`B1`) and `To` (`B2`); defaults are today 00:00 → now |

Notes:
- Rows are buffered and sent once per polling cycle. If Google is unreachable, monitoring and LINE alerts continue; records are kept (max 5000 per tab) and retried every 60 s.
- Apps Script: every batch carries an ID and the script ignores a batch it has already written (6 h window), so a retry after a timeout does not create duplicate rows. Option B can duplicate in that case.
- Apps Script quotas apply (free account: ~20,000 web-app calls/day, ~6 min execution per run); one call per tab per cycle is far below this.
- Timestamps are sent with a UTC offset (Apps Script) or as local time (Option B).
- Capacity: a spreadsheet holds 10 million cells. `Readings` uses 6 columns, so 10 devices at 300 s ≈ 17k cells/day (~1.5 years).

## Thresholds and timing

Edit the defaults in `app/config.py`:

| Setting | Default | Meaning |
|---|---|---|
| `Thresholds.temp_min` | 2.0 °C | Lower temperature limit |
| `Thresholds.temp_max` | 8.0 °C | Upper temperature limit |
| `Thresholds.hum_limit` | 80.0 % | Upper humidity limit |
| `Timing.interval` | 60 s | Sensor polling interval |
| `Timing.status_interval` | 120 s | Status report interval (production: `6 * 60 * 60`) |
| `Timing.offline_confirm_polls` | 2 | Consecutive offline polls before confirming `DEVICE OFFLINE` state |

## Behavior

- **Alert**: sent once when a limit is crossed (low temp, high temp, high humidity).
- **Recovery**: sent once when the value returns inside the limit.
- **Status report**: sent per device every `status_interval`, even when readings are abnormal.
- **One message per poll (temperature / humidity)**: when a periodic status report is due in the same poll as an alert or recovery, they are sent as a single `TEMPERATURE STATUS REPORT`: the first line is the current state, and each change of that poll is listed below it as `- ...`. Latches advance and the Events log is written only after LINE accepts that message, so a failed push is retried. When no report is due, each change is still sent as its own message.
- **Offline / online handling (silent in LINE)**: every poll checks the device's online flag first. When a device is offline the cloud keeps returning its last *cached* values, so they are **never** evaluated, shown or logged. After `offline_confirm_polls` consecutive offline polls the device state transitions to offline (and back to online when reconnected). **No `DEVICE STATUS` (ON/OFF) alerts or periodic offline reminders are pushed to LINE** — connectivity changes are only tracked internally and logged to Google Sheets.
- **Read order**: each cycle reads the devices that are online (or not polled yet) first and the currently offline ones last, so a slow or offline device never delays the others.
- **Precautions footer**: every temperature / status-report Flex Message includes a **📋 ข้อควรปฏิบัติ (Precautions)** section at the bottom. The current text is `[DEMO]` placeholder — replace those lines in `line_notifier.py` → `build_flex_message` with the actual procedures for your facility before going live.
- A state flag changes only after at least one enabled channel accepts the message (LINE HTTP 200 / Telegram `ok: true`), so a failed push is retried on the next cycle. Telegram receives exactly the messages LINE does (connectivity changes stay silent on both).
- A failed read on one device does not stop monitoring of the others.
- Tuya error code `1010` (invalid token) triggers a reconnect and one retry.
- Logging errors (Apps Script / Sheets) never interrupt monitoring (see above).
- Online status comes from `GET /v1.0/iot-03/devices/{id}` (`online`); sensor values from the `status` in that response when present, otherwise `/status`: `va_temperature` / `va_humidity`, divided by 10. That is 1–2 Tuya API calls per device per poll; check your Tuya plan's quota or raise `Timing.interval`.
- If the online flag cannot be read (API error, missing permission) the device is skipped for that poll and nothing is reported or logged for it.

## Troubleshooting

| Symptom | Check |
|---|---|
| `Configuration error: Missing .env settings` | Fill in all required keys in `.env` |
| `Tuya API Error` | Access ID/Secret, endpoint region, device linked to the cloud project |
| `LINE Error ... 401/403` | Channel access token; bot must be a member of the group |
| `Telegram Error ... 401` | Bot token is wrong |
| `Telegram Error ... 400/403` | Wrong chat ID, or the bot is not a member of / not allowed to post in the chat |
| `Apps Script ... unauthorized` | `GOOGLE_APPS_SCRIPT_TOKEN` must equal script property `API_TOKEN` |
| `Response is not JSON` | Redeploy the Web App: Execute as **Me**, access **Anyone**; use the `/exec` URL |
| `Google Sheets unavailable` | (Option B) Sheets API enabled, sheet shared with `client_email` as Editor, correct `GOOGLE_SHEET_ID`, JSON path |
| `Sensor data is incomplete` | Data point codes differ from `va_temperature` / `va_humidity` |
| `Online status missing in device info` / `Unable to read device` | The cloud project must be authorized for the *Device Management* API (error `1106` = permission denied); check Device ID and data center |

## Extending

- New data point: add parsing in `tuya_client.py` and a field in `Reading`.
- New notification channel: add a notifier class beside `line_notifier.py` and pass it into `process_device`.
- New log column: extend the row builders in `apps_script_logger.py` and `sheets_logger.py`, the `SCHEMA` in `apps_script/Code.gs`, and the `Report` formulas if needed.
- New alert rule: add a latch to `DeviceState` and a block in `alerts.py`.
- Update precautions text: replace the `[DEMO]` placeholder lines in `build_flex_message` in `line_notifier.py` with the on-call procedures appropriate for each alert condition.
