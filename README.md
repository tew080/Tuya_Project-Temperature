# Tuya T307 Monitor → LINE / Telegram

Polls Tuya T307 temperature/humidity sensors through Tuya Cloud and pushes
**new alerts, ongoing-alert reminders, recovery notices and periodic status reports**
to a LINE group (Flex Messages) and/or a Telegram chat (same content and layout).
Readings (date/time, location, values, status) are logged to Google Sheets through Apps Script, which also builds a daily `Report` of abnormal events and a `Summary` (day / week / month).
Supports up to 10 devices, each with independent alert state and optional per-device limits.

🇹🇭 Thai version: [README.th.md](README.th.md)

## Project structure

```
tuya_monitor/
├── main.py                  # Entry point (python main.py); sets up logging to log/monitor.log
├── requirements.txt         # requests, python-dotenv, tuya-connector-python
├── .env                     # Your settings and secrets (git-ignored, create it yourself)
├── .gitignore
├── apps_script/
│   ├── scrip.gs             # Google Apps Script source (paste into the Sheet's Apps Script editor)
│   └── appsscript.json      # Apps Script manifest (time zone)
├── StartMonitor.bat         # Windows: start the monitor
├── StopMonitor.bat          # Windows: stop the monitor (graceful, via stop.flag)
├── stop.flag                # Temporary: created by StopMonitor.bat, removed by the program
├── log/                     # Created automatically
│   ├── monitor.log          # Program log (rotating, 10 MB x 5 files, important lines only)
│   ├── Start_bot_log.txt    # START lines written by StartMonitor.bat
│   └── Stop_bot_log.txt     # STOP lines written by StopMonitor.bat
├── data/                    # Created automatically
│   ├── spool.db             # Local durable queue of all readings/events (survives crash)
│   ├── state.json           # Alarm latches + start times (survives restart, max 72 h)
│   └── monitor.lock         # Single-instance lock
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
    ├── notifier.py          # Notifier interface + MultiNotifier (fan-out + delayed retry)
    ├── alerts.py            # Alert / ongoing / recovery / offline / read-fail logic + status report
    ├── data_logger.py       # Local SQLite spool, throttling, retry, idempotent batches
    ├── apps_script_logger.py # Backend A: Apps Script Web App
    ├── sheets_logger.py     # Backend B: Sheets API + service account
    ├── state_store.py       # Persist alarm latches across restarts
    ├── health.py            # External heartbeat (dead-man's switch)
    ├── singleton.py         # Single-instance guard
    └── export_spool.py      # Export local spool.db → CSV
```

Only needed for the optional service-account logging (Option B) and **not part of the current folder**: create `credentials/service_account.json` (git-ignored) if you use it.

Call flow: `main.py` → `config.load_settings()` → `monitor.run()` →
`TuyaClient.read_device()` → `alerts.process_device()` → `MultiNotifier.send_flex()` →
`LineNotifier` / `TelegramNotifier`; readings and events go to the data logger (local spool first), which is flushed once per cycle.

## Setup

Python 3.10+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt  # requests>=2.31, python-dotenv>=1.0, tuya-connector-python>=0.1.2
# create .env in the project root (see .env.example or the table below)
python main.py
```

Stop with `Ctrl+C` (pending log records get one last flush attempt). Run the program from the project root: `log/`, `data/` and `stop.flag` are relative to the working directory.

On Windows you can also run it in the background with `StartMonitor.bat` / `StopMonitor.bat` (see *Windows scripts and logs* below).

`.env` is read from the project root first, then from the default lookup location (values already set are not overridden).

## Windows scripts and logs

| File | What it does |
|---|---|
| `StartMonitor.bat` | Creates `log/` if missing, force-stops an older `main.py` instance (only `pythonw.exe` processes running `main.py`), deletes a leftover `stop.flag`, appends a `START` line to `log/Start_bot_log.txt`, then starts `main.py` hidden with `pythonw.exe` |
| `StopMonitor.bat` | Appends `STOP` lines to `log/Stop_bot_log.txt`, creates `stop.flag`, waits 75 s, then force-terminates any `main.py` still running |

- **Graceful stop**: the program checks for `stop.flag` at the start of every cycle. When found it deletes the flag, leaves the loop and flushes pending log records before exiting. The 75 s wait covers one 60 s polling interval plus the flush; if you change `POLL_INTERVAL`, adjust `timeout /t 75` in `StopMonitor.bat` too. The force-kill fallback (and the one in `StartMonitor.bat`) skips the flush, so buffered records may be lost.
- **Python path**: `StartMonitor.bat` runs `C:\Python315\pythonw.exe` — change it to your own `pythonw.exe`. It uses that interpreter, not `.venv`, so the dependencies must be installed there (or point the path to `.venv\Scripts\pythonw.exe`).
- **No console**: `pythonw.exe` has no console, so `main.py` redirects `print()` and errors to `log/monitor.log`. When started from a terminal, output goes to the console (unfiltered) and to the log file.

### `log/monitor.log`

Rotating file (10 MB x 5 files). It deliberately keeps only important lines:

- **Kept**: startup / connection success (`Connected successfully!`, `Multi-device monitoring started`, `Google Sheets connected`, `Apps Script connected`), recoveries (`… recovered`, `… readable again`, `Tuya reconnected successfully!`), all warnings, and any line that reports a problem (error, failed, unavailable, unable, invalid, incomplete, missing, timeout, `No devices readable`, `retry in`, `dropping`, …).
- **Not written**: routine reading lines, alert / `[RECOVERED]` / `STATUS REPORT` push confirmations (`… notification sent: …`), and offline-confirmation lines.

## Configuration (.env)

See also the ready-to-copy file **`.env.example`** (Thai comments).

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

Per-device limits are optional and independent: a key that is not set keeps the global value (`TUYA_TEMP_MIN` / `TUYA_TEMP_MAX` / `TUYA_HUM_LIMIT`, or the built-in default). Values must be finite numbers, and when any override is set `TUYA_TEMP_MIN_n` must be lower than `TUYA_TEMP_MAX_n` (checked after merging with the defaults). The number `n` is the same as in `TUYA_DEVICE_ID_n`.

Duplicate device IDs are rejected at startup. Blank device IDs are skipped.

### Global limits and timing (optional)

Defaults live in `app/config.py`; any of these keys overrides them. Invalid values stop the program at startup with a `Configuration error`.

| Key | Default | Description |
|---|---|---|
| `TUYA_TEMP_MIN` | `2.0` | Lower temperature limit (°C) for all devices without their own `TUYA_TEMP_MIN_n` |
| `TUYA_TEMP_MAX` | `8.0` | Upper temperature limit (°C); must be higher than `TUYA_TEMP_MIN` |
| `TUYA_HUM_LIMIT` | `80.0` | Upper humidity limit (%, 0–100) |
| `POLL_INTERVAL` | `60` | Seconds between sensor reads (integer > 0) |
| `ALERT_REPEAT_INTERVAL` | `300` | Seconds between `[ONGOING]` reminders while a device stays out of range |
| `REPORT_INTERVAL` | `21600` | Seconds between `STATUS REPORT` messages for devices inside their limits |
| `OFFLINE_CONFIRM_POLLS` | `2` | Consecutive offline polls before a device is confirmed offline |
| `OFFLINE_ALERT_AFTER` | `900` | Seconds offline before a real DEVICE OFFLINE alert is sent (0 = never) |
| `READ_FAIL_ALERT_POLLS` | `5` | Consecutive failed API reads before a CANNOT READ DEVICE alert |
| `ALERT_CONFIRM_POLLS` | `1` | Consecutive out-of-range polls before the first alert is sent |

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
```

The values are also sent to the Apps Script on startup (shown in the explanation blocks). If you raise `POLL_INTERVAL`, raise `timeout /t 75` in `StopMonitor.bat` too.

### Heartbeat (optional)

| Key | Default | Description |
|---|---|---|
| `HEARTBEAT_URL` | – | External dead-man's-switch URL (healthchecks.io, Uptime Kuma push, etc.) |
| `HEARTBEAT_INTERVAL` | `300` | Seconds between successful pings |

If the whole monitor stops (PC off, crash, hang, no internet) the pings stop and the external service raises the alarm.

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
2. Replace the editor content with `scrip.gs`. Optional: enable *Project Settings → Show "appsscript.json"* and paste `appsscript.json` (set your time zone).
3. **Project Settings → Script properties → Add**: `API_TOKEN` = a long random secret, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
4. **Deploy → New deployment → Web app**: *Execute as* **Me**, *Who has access* **Anyone** → authorize → copy the Web app URL (`.../exec`).
5. In `.env`: `GOOGLE_APPS_SCRIPT_URL=<url>` and `GOOGLE_APPS_SCRIPT_TOKEN=<same secret>`.
6. Set the spreadsheet time zone (**File → Settings**, e.g. `Asia/Bangkok`) to match yours: the script uses it to pick the daily `Readings_` tab, to decide what "today" is for `Report`, and for the summaries.
7. In the Apps Script editor run `installTriggers` once (and authorize): it creates the hourly trigger that refreshes `Summary`. After updating from an older script version, also run `rebuildAllSummaries` once.

After editing `scrip.gs`, use **Deploy → Manage deployments → Edit → New version**; the URL stays the same.

On startup the program sends a `setup` request with the device list (ID + name) and the **global** limits and timing (`temp_min`, `temp_max`, `hum_limit`, `log_interval`, `repeat_interval`, `offline_after`). The script shows them in the explanation block next to each tab and also creates the tabs and removes the legacy `Daily_Summary` / `Weekly_Summary` / `Monthly_Summary` tabs. Per-device limit overrides from `.env` are not sent to the script, so those blocks show the global limits only. Until the first `setup` arrives, the script's built-in defaults (2–8 °C, 80 %) are shown.

Security: the URL alone does nothing — every request must carry the token (checked in constant time) or it is rejected before touching the sheet. Treat both values as secrets; the deployment URL is removed from error logs. Cell values are stored as plain text, so a location name like `=HYPERLINK(...)` is never evaluated.

### Option B — service account (Sheets API)

1. Google Cloud Console: enable **Google Sheets API** → create a **service account** → add a **JSON key** → save as `credentials/service_account.json`.
2. Share the sheet (**Editor**) with the service account's `client_email`.
3. `pip install "gspread>=6.0"` (not in `requirements.txt`), then set `GOOGLE_SHEET_ID` (ID or full URL) in `.env`.

The tabs and the `Report` sheet (headers, `From`/`To`, summary formulas) are created automatically on connect. Text cells are written with a leading `'` so they are never evaluated as formulas. The `Report` header and per-device rows (up to 100) are rewritten at every start; your edited `From` / `To` values are kept.

### Tabs (created automatically)

Tabs built by the script (`scrip.gs`); headers and explanation blocks are in Thai:

| Tab | Content |
|---|---|
| `Readings_YYYY-MM-DD` | One tab per day (current month only). Columns: date-time, device name, device ID, temperature, humidity, status — one row per device every `LOG_INTERVAL`, plus an immediate row whenever that device's status changes. Status is `OK` or a comma-separated list of `TEMP LOW` / `TEMP HIGH` / `HUMIDITY HIGH`. While a device is offline (after confirmation) status = `OFFLINE` and the values are **blank**. Rows are colored in alternating yellow per batch, the status text by severity |
| `YYYY-MM` | Raw archive of a finished month: the day tabs are merged into one tab (the row count is verified before the day tabs are deleted). Archives older than `KEEP_MONTHS` are deleted |
| `Report` | **Today's** abnormal events only, newest first: a row is written only when a device's state changes (`TEMP LOW`, `TEMP HIGH`, `HUMIDITY HIGH`, `OFFLINE`, `TEMP RECOVERED`, `HUMIDITY RECOVERED`, `ONLINE`). Derived from `Readings` only, so `[ONGOING]` reminders are not repeated here. Cleared when a new day starts. Yellow rows = added by the latest update; a block on the right shows the current state of each device that had an event today |
| `Summary` | Day / week / month statistics in one tab: min / max / avg temperature, avg humidity and the number of `Readings` rows with `TEMP HIGH`, `TEMP LOW`, `HUMIDITY HIGH`, `OFFLINE` per device. Rows: **day** = today only; **week** = Monday–Sunday weeks of the current month (clipped at the 1st, cleared when a new month starts); **month** = last `KEEP_MONTHS` months. Offline rows are excluded from min / max / avg. Counts are rows, not events (≈ time = count × `LOG_INTERVAL`) |

Notes:
- The program's `Events` batches are acknowledged but **not stored** by the Apps Script, because `Readings` already carries every state change. So there are no `STATUS REPORT`, `DEVICE OFFLINE` or `DEVICE ONLINE` rows in the sheet; offline shows as `OFFLINE` rows in `Readings` and as `OFFLINE` / `ONLINE` rows in `Report`.
- `Summary` is refreshed by the hourly trigger (`installTriggers`) and about one minute after the first data of a new day, so the current day / week / month can lag by up to an hour.
- Retention is set by `KEEP_MONTHS` in the script (default 12, current month included; `0` = never delete). Date-time cells use the spreadsheet time zone.

### Local durable spool

Every reading and event is first written to a local SQLite file (`data/spool.db`) and only marked "sent" after the backend confirms the batch. A crash, reboot or a long Sheets outage therefore loses nothing. The file is also a permanent local copy of all data.

Export anytime:

```bash
python -m app.export_spool readings.csv                 # all readings
python -m app.export_spool events.csv events            # all events
python -m app.export_spool out.csv readings 2026-11-01  # from a date
```

Logging behavior:
- Readings are throttled to one row per device every `LOG_INTERVAL`, except that the first reading of a device and any status change (e.g. `OK` → `TEMP HIGH`) are logged immediately.
- Rows are buffered in the local spool and sent once per polling cycle (readings first, then events), up to 1000 records per request. If Google is unreachable, monitoring and notifications continue; records stay in the spool and are retried every 60 s.
- Apps Script: every batch carries an ID and the script ignores a batch it has already written (6 h window), so a retry after a timeout does not create duplicate rows.
- Requests time out after 30 s (Apps Script, to allow for cold starts) or 15 s (Sheets API); a timeout is handled like any other write failure (retried later).
- Timestamps are sent with a UTC offset; the script picks the day tab and "today" by the spreadsheet time zone.

## Thresholds and timing

Set them in `.env` (see *Global limits and timing*); the built-in defaults in `app/config.py` apply to keys that are not set. Per-device temperature/humidity limits can also be set in `.env` (see *Devices*).

| Setting | `.env` key | Default | Meaning |
|---|---|---|---|
| `Thresholds.temp_min` | `TUYA_TEMP_MIN` | 2.0 °C | Lower temperature limit |
| `Thresholds.temp_max` | `TUYA_TEMP_MAX` | 8.0 °C | Upper temperature limit |
| `Thresholds.hum_limit` | `TUYA_HUM_LIMIT` | 80.0 % | Upper humidity limit |
| `Timing.interval` | `POLL_INTERVAL` | 60 s | Sensor polling interval |
| `Timing.alert_repeat_interval` | `ALERT_REPEAT_INTERVAL` | 300 s (5 min) | Minimum time between `[ONGOING]` reminders (per alarm kind) |
| `Timing.report_interval` | `REPORT_INTERVAL` | 21600 s (6 h) | Periodic `STATUS REPORT` interval for devices inside their limits |
| `Timing.offline_confirm_polls` | `OFFLINE_CONFIRM_POLLS` | 2 | Consecutive offline polls before the device is confirmed offline |
| `Timing.offline_alert_after` | `OFFLINE_ALERT_AFTER` | 900 s (15 min) | Prolonged offline → one DEVICE OFFLINE alert (0 = never) |
| `Timing.read_fail_alert_polls` | `READ_FAIL_ALERT_POLLS` | 5 | Consecutive failed API reads → CANNOT READ DEVICE alert |
| `Timing.alert_confirm_polls` | `ALERT_CONFIRM_POLLS` | 1 | Consecutive out-of-range polls before first alert |

## Behavior

Messages are sent per device. Each message is a LINE Flex Message and/or a Telegram message with the title, location, device ID, temperature, humidity, connection state, detail text, timestamp and (for alerts) the precautions section.

### Temperature / humidity alerts

- **New alert**: sent once when a limit is crossed and stays crossed for `ALERT_CONFIRM_POLLS` consecutive polls — `TEMPERATURE TOO LOW`, `TEMPERATURE TOO HIGH` or `HUMIDITY TOO HIGH`, with the **real start time** in the title, e.g. `TEMPERATURE TOO HIGH (started 14:03:21)` (no tag). The detail shows the limit and, for temperature, the allowed range.
- **`[ONGOING]` reminder**: while the value stays out of range, the alert is repeated every `ALERT_REPEAT_INTERVAL` (own timer **per alarm kind**) with the original start time in the title and how long it has lasted in the detail.
- **`[RECOVERED]` notice**: sent once when the value returns inside the limit, with the total duration of the problem.
- **Telegram threading**: on Telegram, `[ONGOING]` reminders and the `[RECOVERED]` notice are sent as replies to the message that started the alarm, so each episode forms one thread (LINE has no threading). The link between messages is kept in memory only; after a restart, or if the start message was never delivered, they arrive as plain messages.
- **One message per event**: if several conditions change in the same poll, each gets its own message (order: temp low → temp high → humidity).

### Offline and connectivity

- Every poll checks the device's online flag first. When a device is offline the cloud keeps returning its last *cached* values, so they are **never** evaluated, shown or logged as temperature/humidity.
- After `OFFLINE_CONFIRM_POLLS` consecutive offline polls the device is confirmed offline.
- **Short outages** stay silent in LINE/Telegram (only written to the Events log / local spool).
- **Prolonged outage** (`OFFLINE_ALERT_AFTER` seconds, default 15 min) → one real **DEVICE OFFLINE** alert is sent. When the device comes back → **[RECOVERED] DEVICE ONLINE** with the total offline duration.
- Periodic offline reminders are silent by design (internal timer only).

### Cannot read device (API / network)

- If the Tuya Cloud call fails for `READ_FAIL_ALERT_POLLS` consecutive polls → one **CANNOT READ DEVICE** alert.
- When data becomes available again → **[RECOVERED] DEVICE READABLE AGAIN**.

### Status report

- **`STATUS REPORT`**: sent per device every `REPORT_INTERVAL` (6 h), **only while the device is inside all of its limits** (a device that is out of range gets alerts and reminders instead). It has its own timer and is not affected by alerts.

### Delivery, retry and state

- Alert latches, timers and the Events log are updated only after at least one enabled channel accepts the message (LINE HTTP 200 / Telegram `ok: true`), so a failed push is retried on the next poll.
- With both channels enabled, a message counts as delivered if either accepts it; every channel always receives it. A channel that missed a message while another delivered it keeps a small queue and later re-sends it prefixed with `[DELAYED]`.
- **State persistence**: alarm latches (`temp_low_alert` …) and the real start times (`*_since`) are saved to `data/state.json` after every cycle. After a restart the monitor restores them (file older than 72 h is ignored). A device that is still out of range continues the same episode instead of being announced as a brand-new alert.
- Single-instance lock (`data/monitor.lock`) prevents a second copy from running and duplicating alerts/rows.

### Other details

- **Read order**: each cycle reads the devices that are online (or not polled yet) first and the currently offline ones last, so a slow or offline device never delays the others.
- **Cycle timing**: the sleep after each cycle is `Timing.interval` minus the time the cycle took, so polls stay evenly spaced instead of drifting.
- **Failure handling**: a failed read on one device does not stop monitoring of the others. The Tuya client reconnects (and retries that request once) only on a network failure or an expired token (code `1010`); other API errors (e.g. `1106` permission denied) are reported without reconnecting. If no device can be read for 3 cycles in a row, the client reconnects; an unexpected error in the loop also triggers a reconnect.
- **Logging errors** (Apps Script / Sheets) never interrupt monitoring.
- **Precautions section**: new-alert and `[ONGOING]` messages end with a **📋 ข้อควรปฏิบัติ (Precautions)** section; `[RECOVERED]` and `STATUS REPORT` messages do not include it. The default text is defined in `PRECAUTION_LINES` in `app/line_notifier.py` — adapt it to the actual procedures of your facility. Telegram uses the same lines.
- **Telegram format**: the LINE header color becomes a status emoji (🔵 low, 🔴 high/offline, 🟠 humidity, 🟢 OK/recovered, ⚫ other). Text is HTML, capped at 4096 characters (detail capped at 2000). On HTTP 429 the sender waits up to 10 s once and retries; longer waits are left to the next poll. The bot token is removed from error logs.
- **Console output**: one line per device per poll — `timestamp | name | ONLINE | Temperature | Humidity`, or `OFFLINE since …` (with `confirming n/N` until confirmed) — plus a line for every notification sent.
- **Tuya data**: online status comes from `GET /v1.0/iot-03/devices/{id}` (`online`); sensor values from the `status` in that response when present, otherwise `/status`: `va_temperature` / `va_humidity`, divided by 10. That is 1–2 Tuya API calls per device per poll; check your Tuya plan's quota or raise `POLL_INTERVAL`.
- If the online flag cannot be read (API error, missing permission) the device is skipped for that poll and nothing is reported or logged for it (the read-fail counter still increases).

## Troubleshooting

| Symptom | Check |
|---|---|
| `Configuration error: Missing .env settings` | Fill in all required keys in `.env` |
| `Missing .env settings for LINE / Telegram: …` | A channel has only one of its two keys set; set both or neither |
| `No notification channel configured` | Set LINE and/or Telegram keys |
| `No Tuya devices configured` / `Duplicate Tuya Device ID` | Set at least one `TUYA_DEVICE_ID_n`; each ID must be unique |
| `TUYA_… must be a number` / `must be lower than` | Limit keys (global and per-device): numeric values, min below max, humidity 0–100 |
| `POLL_INTERVAL` / `ALERT_REPEAT_INTERVAL` / … `must be an integer` / `greater than 0` | Use whole numbers greater than 0 (or ≥ 0 for `OFFLINE_ALERT_AFTER`) |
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
| `Report` / `Summary` empty or out of date (Option A) | `Report` fills only when a device changes state today. For `Summary`, run `installTriggers` once (hourly refresh) and `rebuildAllSummaries` after a script update; check that the spreadsheet time zone is correct |
| `Apps Script error: Each row needs 6 columns` / `Invalid timestamp` / `Unknown sheet` | The script and `apps_script_logger.py` are out of sync: redeploy the current script (**New version**) |
| `Google Sheets unavailable` | (Option B) Sheets API enabled, sheet shared with `client_email` as Editor, correct `GOOGLE_SHEET_ID`, JSON path, `gspread` installed |
| `Google service account file not found` | Check `GOOGLE_SERVICE_ACCOUNT_FILE` |
| `… unavailable (monitoring continues, retry in 60s)` / `write failed (will retry)` | Logging backend problem; data stays in the local spool and is retried |
| `Another monitor instance is already running` | Only one instance is allowed; stop the other one first |
| Little or nothing in `log/monitor.log` | Expected: it keeps only startup / recovery lines and problems. Run `python main.py` in a terminal to see every line |
| `Sensor data is incomplete` | Data point codes differ from `va_temperature` / `va_humidity` |
| `Online status missing in device info` / `Unable to read device` | The cloud project must be authorized for the *Device Management* API (error `1106` = permission denied); check Device ID and data center |
