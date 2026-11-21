# Tuya T307 Monitor → LINE / Telegram

Polls Tuya T307 temperature/humidity sensors through Tuya Cloud and pushes
**new alerts, ongoing-alert reminders, recovery notices and periodic status reports**
to a LINE group (Flex Messages) and/or a Telegram chat (same content and layout).
Every reading (date/time, location, values, status) and every event is logged to Google Sheets.
Supports up to 10 devices, each with independent alert state and optional per-device limits.

🇹🇭 Thai version: [README.th.md](README.th.md)

## Project structure

```
tuya_monitor/
├── main.py                  # Entry point (python main.py)
├── requirements.txt
├── .env                     # Your settings and secrets (git-ignored, create it yourself)
├── .gitignore
├── StartMonitor.bat         # Windows: start the monitor
├── StopMonitor.bat          # Windows: stop the monitor
├── log/
│   ├── Start_bot_log.txt    # Output written by StartMonitor.bat
│   ├── Start_error_log.txt  # Errors written by StartMonitor.bat
│   └── Stop_bot_log.txt     # Output written by StopMonitor.bat
├── README.md
├── README.th.md
└── app/
    ├── __init__.py
    ├── config.py            # .env loading/validation, thresholds, timing, device list
    ├── monitor.py           # Polling loop (run)
    ├── models.py            # Device, Reading, DeviceSnapshot, DeviceState
    ├── tuya_client.py       # Tuya Cloud connect, read_device / read_sensor, auto-reconnect
    ├── line_notifier.py     # Flex Message builder + LINE push (also holds the shared message text)
    ├── telegram_notifier.py # Same message as HTML text + Telegram sendMessage
    ├── notifier.py          # Notifier interface + MultiNotifier (fan-out to all channels)
    ├── alerts.py            # Alert / ongoing / recovery logic + periodic status report
    ├── data_logger.py       # Buffering, throttling, retry, idempotent batches (shared)
    ├── apps_script_logger.py # Backend A: Apps Script Web App
    └── sheets_logger.py     # Backend B: Sheets API + service account
```

Only needed for Google Sheets logging, and **not part of the current folder** — create them if you use the option:

| Path | Used by |
|---|---|
| `apps_script/Code.gs`, `apps_script/appsscript.json` | Option A (Apps Script): pasted into the Sheet's Apps Script editor |
| `credentials/service_account.json` | Option B (service account), git-ignored |

Call flow: `main.py` → `config.load_settings()` → `monitor.run()` →
`TuyaClient.read_device()` → `alerts.process_device()` → `MultiNotifier.send_flex()` →
`LineNotifier` / `TelegramNotifier`; readings and events go to the data logger, which is flushed once per cycle.

## Setup

Python 3.10+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt  # requests, python-dotenv, tuya-connector-python
# create .env in the project root (see the table below)
python main.py
```

Stop with `Ctrl+C` (pending log records get one last flush attempt).

On Windows you can also use `StartMonitor.bat` / `StopMonitor.bat`; their output goes to the files in `log/`.

`.env` is read from the project root first, then from the default lookup location (values already set are not overridden).

## Configuration (.env)

### Required and notification channels

| Key | Required | Description |
|---|---|---|
| `TUYA_ACCESS_ID` | ✅ | Access ID from Tuya IoT Platform |
| `TUYA_ACCESS_SECRET` | ✅ | Access Secret from Tuya IoT Platform |
| `TUYA_API_ENDPOINT` | ✅ | e.g. `https://openapi.tuyaus.com` (use the data center of your project) |
| `LINE_CHANNEL_ACCESS_TOKEN` | ⚠️ | LINE Bot channel access token (set together with `LINE_GROUP_ID`) |
| `LINE_GROUP_ID` | ⚠️ | Target LINE group ID |
| `TELEGRAM_BOT_TOKEN` | ⚠️ | Bot token from @BotFather (set together with `TELEGRAM_CHAT_ID`) |
| `TELEGRAM_CHAT_ID` | ⚠️ | Target chat/group/channel ID (groups are negative, e.g. `-1001234567890`) or `@channelname` |
| `TELEGRAM_MESSAGE_THREAD_ID` | – | Optional topic ID (positive integer) when the target is a forum group |

⚠️ At least one complete channel (LINE and/or Telegram) is required; both can be enabled at once. A channel with only one of its two keys set is a configuration error.

**Telegram setup:** create a bot with @BotFather, add it to the group (and allow it to post), send any message in the group, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` to read `chat.id`.

### Devices (up to 10)

| Key | Required | Description |
|---|---|---|
| `TUYA_DEVICE_ID_1` … `_10` | ≥1 device | Device IDs. `TUYA_DEVICE_ID` (legacy) also works for device 1 |
| `TUYA_DEVICE_NAME_1` … `_10` | optional | Display name / location. Device 1 also accepts `TUYA_DEVICE_NAME` / `LOCATION_NAME`. Default: `T307 Device N` |
| `TUYA_TEMP_MIN_1` … `_10` | optional | Per-device lower temperature limit (°C) |
| `TUYA_TEMP_MAX_1` … `_10` | optional | Per-device upper temperature limit (°C) |
| `TUYA_HUM_LIMIT_1` … `_10` | optional | Per-device upper humidity limit (%, 0–100) |

Per-device limits are optional and independent: a key that is not set keeps the global default from `Thresholds`. Values must be finite numbers, and when any override is set `TUYA_TEMP_MIN_n` must be lower than `TUYA_TEMP_MAX_n` (checked after merging with the defaults). The number `n` is the same as in `TUYA_DEVICE_ID_n`.

Duplicate device IDs are rejected at startup. Blank device IDs are skipped.

### Google Sheets logging (optional)

| Key | Required | Description |
|---|---|---|
| `GOOGLE_APPS_SCRIPT_URL` | optional | Apps Script Web App URL (Option A), must start with `https://script.google.com/`. Enables logging |
| `GOOGLE_APPS_SCRIPT_TOKEN` | with the URL | Must equal the script property `API_TOKEN` |
| `GOOGLE_SHEET_ID` | optional | Option B: spreadsheet ID or full URL |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | optional | Option B: JSON path (default `credentials/service_account.json`, relative paths are resolved from the project root; the file must exist) |
| `LOG_INTERVAL` | optional | Seconds between routine reading rows per device (default `300`, must be an integer > 0) |

If neither Option A nor Option B is configured, logging is disabled and the monitor still runs.

## Google Sheets logging

Two ways to write to a sheet; pick one. If both are configured, Apps Script is used.

### Option A — Apps Script (recommended, no service account)

1. Create a Google Sheet → **Extensions → Apps Script**.
2. Replace the editor content with `apps_script/Code.gs`. Optional: enable *Project Settings → Show "appsscript.json"* and paste `apps_script/appsscript.json` (set your time zone).
3. **Project Settings → Script properties → Add**: `API_TOKEN` = a long random secret, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
4. **Deploy → New deployment → Web app**: *Execute as* **Me**, *Who has access* **Anyone** → authorize → copy the Web app URL (`.../exec`).
5. In `.env`: `GOOGLE_APPS_SCRIPT_URL=<url>` and `GOOGLE_APPS_SCRIPT_TOKEN=<same secret>`.
6. Set the spreadsheet time zone (**File → Settings**) to match yours: `Report` uses it for `TODAY()` / `NOW()`.

After editing `Code.gs`, use **Deploy → Manage deployments → Edit → New version**; the URL stays the same.

On startup the program sends a `setup` request with the device list (ID + name) and the **global** limits and timing (`temp_min`, `temp_max`, `hum_limit`, `log_interval`, `repeat_interval`, `offline_after`). Per-device limit overrides from `.env` are not sent to the script.

Security: the URL alone does nothing — every request must carry the token (checked in constant time) or it is rejected before touching the sheet. Treat both values as secrets; the deployment URL is removed from error logs. Cell values are stored as plain text, so a location name like `=HYPERLINK(...)` is never evaluated.

### Option B — service account (Sheets API)

1. Google Cloud Console: enable **Google Sheets API** → create a **service account** → add a **JSON key** → save as `credentials/service_account.json`.
2. Share the sheet (**Editor**) with the service account's `client_email`.
3. `pip install "gspread>=6.0"` (not in `requirements.txt`), then set `GOOGLE_SHEET_ID` (ID or full URL) in `.env`.

The tabs and the `Report` sheet (headers, `From`/`To`, summary formulas) are created automatically on connect. Text cells are written with a leading `'` so they are never evaluated as formulas. The `Report` header and per-device rows (up to 100) are rewritten at every start; your edited `From` / `To` values are kept.

### Tabs (created automatically)

| Tab | Content |
|---|---|
| `Readings` | `Timestamp`, `Location`, `Device ID`, `Temperature (°C)`, `Humidity (%)`, `Status` — one row per device every `LOG_INTERVAL`, plus an immediate row whenever that device's status changes. `Status` is `OK`, or a comma-separated list of `TEMP LOW` / `TEMP HIGH` / `HUMIDITY HIGH`. While a device is offline (after confirmation) `Status` = `OFFLINE` and the values are **blank** |
| `Events` | `Timestamp`, `Location`, `Device ID`, `Event`, `Temperature`, `Humidity`, `Detail`. Event values: `[NEW] …`, `[ONGOING] …`, `[RECOVERED] …`, `STATUS REPORT`, `DEVICE OFFLINE`, `DEVICE ONLINE` |
| `Report` | Per-location summary (samples, min/max/avg temperature and humidity, alert count, offline events) for a **date-time range** (offline rows are excluded from the statistics): edit `From` (`B1`) and `To` (`B2`); defaults are today 00:00 → now |

`Report` notes (Option B formulas): the *Alerts* column counts `Events` rows whose name contains `TOO`, i.e. both `[NEW]` and `[ONGOING]` alert messages (not recoveries); *Offline Events* counts `DEVICE OFFLINE`.

Logging behavior:
- Readings are throttled to one row per device every `LOG_INTERVAL`, except that the first reading of a device and any status change (e.g. `OK` → `TEMP HIGH`) are logged immediately.
- Rows are buffered and sent once per polling cycle (readings first, then events), up to 1000 records per request. If Google is unreachable, monitoring and notifications continue; records are kept in memory (max 5000 per kind, oldest dropped when full) and retried every 60 s. Buffered data is lost if the program is stopped.
- Apps Script: every batch carries an ID and the script ignores a batch it has already written (6 h window), so a retry after a timeout does not create duplicate rows. Option B can duplicate in that case.
- Apps Script quotas apply (free account: ~20,000 web-app calls/day, ~6 min execution per run); one call per tab per cycle is far below this.
- Timestamps are sent with a UTC offset (Apps Script) or as local time (Option B).
- Capacity: a spreadsheet holds 10 million cells. `Readings` uses 6 columns, so 10 devices at 300 s ≈ 17k cells/day (~1.5 years).

## Thresholds and timing

Edit the defaults in `app/config.py` (per-device temperature/humidity limits can also be set in `.env`, see above):

| Setting | Default | Meaning |
|---|---|---|
| `Thresholds.temp_min` | 2.0 °C | Lower temperature limit |
| `Thresholds.temp_max` | 8.0 °C | Upper temperature limit |
| `Thresholds.hum_limit` | 80.0 % | Upper humidity limit |
| `Timing.interval` | 60 s | Sensor polling interval |
| `Timing.alert_repeat_interval` | 300 s (5 min) | Minimum time between messages for a device while it stays out of range (`[ONGOING]` reminders) |
| `Timing.report_interval` | 21600 s (6 h) | Periodic `STATUS REPORT` interval for devices inside their limits |
| `Timing.offline_confirm_polls` | 2 | Consecutive offline polls before the device is confirmed offline |
| `Timing.status_interval` | 120 s | Internal offline-reminder timer only. Offline reminders are silent (not sent to LINE/Telegram and not logged), so this has no visible effect |

## Behavior

Messages are sent per device. Each message is a LINE Flex Message and/or a Telegram message with the title, location, device ID, temperature, humidity, connection state, detail text, timestamp and the precautions section.

- **`[NEW]` alert**: sent once when a limit is crossed — `TEMPERATURE TOO LOW`, `TEMPERATURE TOO HIGH` or `HUMIDITY TOO HIGH`. The detail shows the limit, the start time and, for temperature, the allowed range.
- **`[ONGOING]` reminder**: while the value stays out of range, the alert is repeated every `alert_repeat_interval` (5 min) with how long it has lasted and when it started. The reminder timer is per device and shared by all of its alert types; it is restarted by any alert message sent for that device.
- **`[RECOVERED]` notice**: sent once when the value returns inside the limit, with the total duration of the problem.
- **One message per event**: if several conditions change in the same poll, each gets its own message (order: temp low → temp high → humidity).
- **`STATUS REPORT`**: sent per device every `report_interval` (6 h), **only while the device is inside all of its limits** (a device that is out of range gets alerts and reminders instead). It has its own timer, which starts when the program starts, and is not affected by alerts. Each report is also logged to the `Events` tab.
- **Delivery and retry**: alert latches, timers and the `Events` log are updated only after at least one enabled channel accepts the message (LINE HTTP 200 / Telegram `ok: true`), so a failed push is retried on the next poll. With both channels enabled, a message counts as delivered if either accepts it, and every channel always receives it.
- **Offline / online handling (silent in LINE and Telegram)**: every poll checks the device's online flag first. When a device is offline the cloud keeps returning its last *cached* values, so they are **never** evaluated, shown or logged. After `offline_confirm_polls` consecutive offline polls the device is confirmed offline (and back online when it reconnects). **No `DEVICE STATUS` (ON/OFF) messages or periodic offline reminders are sent to LINE or Telegram** — connectivity changes are only tracked internally and logged to Google Sheets (`DEVICE OFFLINE` / `DEVICE ONLINE` events, plus `OFFLINE` rows with blank values in `Readings`). The first poll of a device that is online is not logged as an event.
- **Restart**: alert latches and timers live in memory only. After a restart, a device that is still out of range is announced again as `[NEW]`, and the report timer starts over.
- **Read order**: each cycle reads the devices that are online (or not polled yet) first and the currently offline ones last, so a slow or offline device never delays the others.
- **Failure handling**: a failed read on one device does not stop monitoring of the others. Any Tuya API error triggers a reconnect and one retry of that request. If no device can be read for 3 cycles in a row, the client reconnects; an unexpected error in the loop also triggers a reconnect.
- **Logging errors** (Apps Script / Sheets) never interrupt monitoring.
- **Precautions footer**: every message includes a **📋 ข้อควรปฏิบัติ (Precautions)** section at the bottom. The current text is a `[DEMO]` placeholder — replace `PRECAUTION_LINES` in `app/line_notifier.py` with the actual procedures for your facility before going live. Telegram uses the same lines.
- **Telegram format**: the LINE header color becomes a status emoji (🔵 low, 🔴 high, 🟠 humidity, 🟢 OK/recovered, ⚫ other). Text is HTML, capped at 4096 characters (detail capped at 2000). On HTTP 429 the sender waits up to 10 s once and retries; longer waits are left to the next poll. The bot token is removed from error logs.
- **Console output**: one line per device per poll — `timestamp | name | ONLINE | Temperature | Humidity`, or `OFFLINE since …` (with `confirming n/N` until confirmed) — plus a line for every notification sent.
- **Tuya data**: online status comes from `GET /v1.0/iot-03/devices/{id}` (`online`); sensor values from the `status` in that response when present, otherwise `/status`: `va_temperature` / `va_humidity`, divided by 10. That is 1–2 Tuya API calls per device per poll; check your Tuya plan's quota or raise `Timing.interval`.
- If the online flag cannot be read (API error, missing permission) the device is skipped for that poll and nothing is reported or logged for it.

## Troubleshooting

| Symptom | Check |
|---|---|
| `Configuration error: Missing .env settings` | Fill in all required keys in `.env` |
| `Missing .env settings for LINE / Telegram: …` | A channel has only one of its two keys set; set both or neither |
| `No notification channel configured` | Set LINE and/or Telegram keys |
| `No Tuya devices configured` / `Duplicate Tuya Device ID` | Set at least one `TUYA_DEVICE_ID_n`; each ID must be unique |
| `TUYA_… must be a number` / `must be lower than` | Per-device limit keys: numeric values, min below max, humidity 0–100 |
| `Tuya API Error` | Access ID/Secret, endpoint region, device linked to the cloud project |
| `Attempting to reconnect to Tuya Cloud…` / `Tuya reconnect failed` | Network connection or credentials; the program keeps retrying |
| `No devices readable (failure n/3)` | Network or Tuya outage; a reconnect happens at 3 |
| `LINE Error ... 401/403` | Channel access token; bot must be a member of the group |
| `Telegram Error ... 401` | Bot token is wrong |
| `Telegram Error ... 400/403` | Wrong chat ID, or the bot is not a member of / not allowed to post in the chat |
| `Telegram Error ... 429` | Rate limit; retried on the next poll when the wait is longer than 10 s |
| `Apps Script ... unauthorized` | `GOOGLE_APPS_SCRIPT_TOKEN` must equal script property `API_TOKEN` |
| `Response is not JSON` | Redeploy the Web App: Execute as **Me**, access **Anyone**; use the `/exec` URL |
| `GOOGLE_APPS_SCRIPT_URL must be the Web App URL` | The URL must start with `https://script.google.com/` |
| `Google Sheets unavailable` | (Option B) Sheets API enabled, sheet shared with `client_email` as Editor, correct `GOOGLE_SHEET_ID`, JSON path, `gspread` installed |
| `Google service account file not found` | Check `GOOGLE_SERVICE_ACCOUNT_FILE` |
| `… unavailable (monitoring continues, retry in 60s)` / `write failed (will retry)` | Logging backend problem; data is buffered and retried |
| `buffer full: dropping oldest …` | Logging has been down for a long time (5000 records per kind) |
| `Sensor data is incomplete` | Data point codes differ from `va_temperature` / `va_humidity` |
| `Online status missing in device info` / `Unable to read device` | The cloud project must be authorized for the *Device Management* API (error `1106` = permission denied); check Device ID and data center |

## Extending

- New data point: add parsing in `tuya_client.py` and a field in `Reading`.
- New notification channel: add a notifier class beside `line_notifier.py` that implements `send_flex(...) -> bool` (see `notifier.py`) and add it to the `channels` list in `monitor.run()`; `MultiNotifier` fans messages out to it.
- New log column: extend the row builders in `apps_script_logger.py` and `sheets_logger.py`, the `SCHEMA` in `apps_script/Code.gs`, and the `Report` formulas if needed.
- New alert rule: add a latch (and start time) to `DeviceState` and a block in `alerts.py`.
- Update precautions text: replace `PRECAUTION_LINES` in `line_notifier.py` with the on-call procedures appropriate for your facility.
- Connectivity messages: `LineNotifier.send_connectivity()` / `build_connectivity_flex()` exist but are unused; connectivity notifications are silent by design.