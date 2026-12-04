"""Environment loading, validation, thresholds and timing."""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field, replace
from datetime import time as dt_time
from pathlib import Path

from dotenv import load_dotenv

from .models import Device

ROOT_DIR = Path(__file__).resolve().parent.parent
MAX_DEVICES = 10


@dataclass(frozen=True)
class Thresholds:
    temp_min: float = 2.0     # °C, lowest acceptable temperature
    temp_max: float = 8.0     # °C, highest acceptable temperature
    hum_limit: float = 80.0   # %RH, highest acceptable humidity


@dataclass(frozen=True)
class Timing:
    interval: int = 60            # seconds between sensor reads
    status_interval: int = 2 * 60  # used for offline reminder only
    alert_repeat_interval: int = 5 * 60  # re-alert while still out of range (seconds)
    offline_confirm_polls: int = 2  # consecutive offline polls before an OFFLINE alert
    report_interval: int = 6 * 60 * 60  # periodic status report for normal devices (seconds)
    offline_alert_after: int = 15 * 60  # sensor offline this long -> one real alert (0 = never)
    read_fail_alert_polls: int = 5      # consecutive failed API reads before a CANNOT READ alert
    alert_confirm_polls: int = 1        # consecutive out-of-range polls before the first alert
    report_times: tuple[dt_time, ...] = ()  # fixed daily clock times; empty = use report_interval
    report_all: bool = False            # False: only normal devices; True: every device
    report_catchup: int = 30 * 60       # a slot is still sent this late (seconds), then skipped

@dataclass(frozen=True)
class DataLogConfig:
    backend: str                       # "apps_script" | "service_account"
    log_interval: int = 300            # seconds between routine reading rows per device
    apps_script_url: str | None = None
    apps_script_token: str | None = None
    sheet_id: str | None = None
    credentials_file: Path | None = None


@dataclass(frozen=True)
class AckConfig:
    enabled: bool = True              # ACK_ENABLED: show the "รับทราบเหตุการณ์" button
    suppress_repeat: bool = False     # ACK_SUPPRESS_REPEAT: stay quiet after an acknowledgement
    resume_after: int = 30 * 60       # ACK_RESUME_AFTER: seconds of silence, then alert again
    pin: bool = False                 # ACK_PIN: pin the event after the first acknowledgement
    unpin_on_end: bool = True         # ACK_UNPIN_ON_END: unpin when the event ends
    steps: bool = True                # STEP_ENABLED: "ดำเนินการแล้ว" checklist buttons per guide step
    staff: dict[str, str] = field(default_factory=dict)   # Telegram user id -> position (step buttons)
    # Fixed position labels for the two acknowledgement buttons (independent of who presses)
    ack_position: str = ""            # ACK_POSITION: position recorded for "รับทราบเหตุการณ์"
    action_ack_position: str = ""     # ACTION_ACK_POSITION: position recorded for "รับทราบผลดำเนินการ"
    # Pinned summary of long-running alarms (Telegram)
    board_after: int = 15 * 60        # BOARD_AFTER: alarm older than this joins the summary (0 = off)
    board_repeat: int = 30 * 60       # BOARD_REPEAT: post the summary again, with sound (0 = never)


@dataclass(frozen=True)
class Settings:
    tuya_access_id: str
    tuya_access_secret: str
    tuya_api_endpoint: str
    line_token: str | None
    line_group_id: str | None
    devices: tuple[Device, ...]
    thresholds: Thresholds = Thresholds()
    timing: Timing = Timing()
    datalog: DataLogConfig | None = None
    telegram_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_thread_id: int | None = None
    heartbeat_url: str | None = None    # external dead-man's-switch ping URL (optional)
    heartbeat_interval: int = 300
    ack: AckConfig = field(default_factory=AckConfig)
    sheet_url: str | None = None        # SHEET_URL: clickable link to the Google Sheet
    sheet_link_all: bool = False        # SHEET_LINK_ALL: link on every message, not only alerts
    sop_url: str | None = None          # SOP_URL: clickable "open SOP" line under the sheet link


def _load_device_thresholds(number: int, base: Thresholds) -> Thresholds | None:
    """Optional per-device limits, e.g. TUYA_TEMP_MIN_2 (for TUYA_DEVICE_ID_2).
    Keys that are not set keep the global limits (`base`); None means no overrides."""
    keys = {
        "temp_min": f"TUYA_TEMP_MIN_{number}",
        "temp_max": f"TUYA_TEMP_MAX_{number}",
        "hum_limit": f"TUYA_HUM_LIMIT_{number}",
    }
    overrides: dict[str, float] = {}
    for field_name, key in keys.items():
        raw = _env(key)
        if raw is None:
            continue
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{key} must be a number, got: {raw!r}") from None
        if not math.isfinite(value):
            raise ValueError(f"{key} must be a finite number, got: {raw!r}")
        overrides[field_name] = value

    if not overrides:
        return None
    limits = replace(base, **overrides)
    if not 0 <= limits.hum_limit <= 100:
        raise ValueError(f"TUYA_HUM_LIMIT_{number} must be between 0 and 100")
    if limits.temp_min >= limits.temp_max:
        raise ValueError(
            f"Device {number}: TUYA_TEMP_MIN_{number} must be lower than TUYA_TEMP_MAX_{number}"
        )
    return limits


def load_devices(base: Thresholds | None = None) -> tuple[Device, ...]:
    """Load up to MAX_DEVICES devices; keeps compatibility with the legacy .env keys."""
    base = base or Thresholds()
    devices: list[Device] = []
    seen_ids: set[str] = set()

    for number in range(1, MAX_DEVICES + 1):
        if number == 1:
            device_id = os.getenv("TUYA_DEVICE_ID_1") or os.getenv("TUYA_DEVICE_ID")
            name = (
                os.getenv("TUYA_DEVICE_NAME_1")
                or os.getenv("TUYA_DEVICE_NAME")
                or os.getenv("LOCATION_NAME")
                or "T307 Device 1"
            )
        else:
            device_id = os.getenv(f"TUYA_DEVICE_ID_{number}")
            name = os.getenv(f"TUYA_DEVICE_NAME_{number}") or f"T307 Device {number}"

        if not device_id or not device_id.strip():
            continue

        device_id = device_id.strip()
        if device_id in seen_ids:
            raise ValueError(f"Duplicate Tuya Device ID found for device {number}")

        seen_ids.add(device_id)
        devices.append(Device(
            id=device_id,
            name=name.strip(),
            thresholds=_load_device_thresholds(number, base),
        ))

    if not devices:
        raise ValueError(
            "No Tuya devices configured. Set TUYA_DEVICE_ID (or TUYA_DEVICE_ID_1) "
            f"and optionally TUYA_DEVICE_ID_2 through TUYA_DEVICE_ID_{MAX_DEVICES} in .env."
        )
    return tuple(devices)


def _load_log_interval() -> int:
    raw = (os.getenv("LOG_INTERVAL") or "300").strip()
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"LOG_INTERVAL must be an integer (seconds), got: {raw!r}")
    if value <= 0:
        raise ValueError("LOG_INTERVAL must be greater than 0")
    return value


def load_datalog_config() -> DataLogConfig | None:
    """Data logging is optional. Apps Script takes precedence over a service account."""
    script_url = (os.getenv("GOOGLE_APPS_SCRIPT_URL") or "").strip()
    sheet_raw = (os.getenv("GOOGLE_SHEET_ID") or "").strip()

    if script_url:
        if not script_url.startswith("https://script.google.com/"):
            raise ValueError(
                "GOOGLE_APPS_SCRIPT_URL must be the Web App URL "
                "(https://script.google.com/macros/s/.../exec)"
            )
        token = (os.getenv("GOOGLE_APPS_SCRIPT_TOKEN") or "").strip()
        if not token:
            raise ValueError("GOOGLE_APPS_SCRIPT_TOKEN is required with GOOGLE_APPS_SCRIPT_URL")
        return DataLogConfig(
            backend="apps_script",
            log_interval=_load_log_interval(),
            apps_script_url=script_url,
            apps_script_token=token,
        )

    if sheet_raw:
        match = re.search(r"/d/([A-Za-z0-9_-]+)", sheet_raw)  # accept a full sheet URL too
        credentials = Path(
            os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE") or "credentials/service_account.json"
        ).expanduser()
        if not credentials.is_absolute():
            credentials = ROOT_DIR / credentials
        if not credentials.is_file():
            raise ValueError(f"Google service account file not found: {credentials}")
        return DataLogConfig(
            backend="service_account",
            log_interval=_load_log_interval(),
            sheet_id=match.group(1) if match else sheet_raw,
            credentials_file=credentials,
        )

    return None


def _env(key: str) -> str | None:
    value = (os.getenv(key) or "").strip()
    return value or None


def _env_number(key: str, default, cast=float):
    """Optional numeric .env value: unset/blank -> default; invalid -> ValueError."""
    raw = _env(key)
    if raw is None:
        return default
    try:
        value = cast(raw)
    except ValueError:
        kind = "an integer" if cast is int else "a number"
        raise ValueError(f"{key} must be {kind}, got: {raw!r}") from None
    if not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number, got: {raw!r}")
    return value


def _positive(key: str, default: int) -> int:
    value = _env_number(key, default, int)
    if value <= 0:
        raise ValueError(f"{key} must be greater than 0")
    return value


def _non_negative(key: str, default: int) -> int:
    value = _env_number(key, default, int)
    if value < 0:
        raise ValueError(f"{key} must be 0 or greater")
    return value


def _flag(key: str, default: bool) -> bool:
    """Optional on/off .env value: only 0 or 1 is accepted."""
    raw = _env(key)
    if raw is None:
        return default
    if raw not in ("0", "1"):
        raise ValueError(f"{key} must be 0 or 1, got: {raw!r}")
    return raw == "1"


def _load_report_times() -> tuple[dt_time, ...]:
    """REPORT_TIMES=08:00,14:00,20:00 -> sorted, de-duplicated times. Blank -> ()."""
    raw = _env("REPORT_TIMES")
    if raw is None:
        return ()
    found: set[dt_time] = set()
    for part in re.split(r"[,;\s]+", raw):
        if not part:
            continue
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", part)
        if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
            raise ValueError(
                f"REPORT_TIMES must be HH:MM values separated by commas "
                f"(e.g. 08:00,14:00,20:00), got: {part!r}"
            )
        found.add(dt_time(int(match.group(1)), int(match.group(2))))
    if not found:
        raise ValueError("REPORT_TIMES has no valid HH:MM value")
    return tuple(sorted(found))


def _load_thresholds() -> Thresholds:
    """Global limits. Defaults live in Thresholds; .env keys override them."""
    base = Thresholds()
    limits = Thresholds(
        temp_min=_env_number("TUYA_TEMP_MIN", base.temp_min),
        temp_max=_env_number("TUYA_TEMP_MAX", base.temp_max),
        hum_limit=_env_number("TUYA_HUM_LIMIT", base.hum_limit),
    )
    if limits.temp_min >= limits.temp_max:
        raise ValueError("TUYA_TEMP_MIN must be lower than TUYA_TEMP_MAX")
    if not 0 <= limits.hum_limit <= 100:
        raise ValueError("TUYA_HUM_LIMIT must be between 0 and 100")
    return limits


def _load_timing() -> Timing:
    """Polling / alert timing. Defaults live in Timing; .env keys override them."""
    base = Timing()
    interval = _positive("POLL_INTERVAL", base.interval)
    report_catchup = _positive("REPORT_CATCHUP", base.report_catchup)
    if report_catchup < interval:
        raise ValueError("REPORT_CATCHUP must be at least POLL_INTERVAL")
    return Timing(
        interval=interval,
        status_interval=base.status_interval,
        alert_repeat_interval=_positive("ALERT_REPEAT_INTERVAL", base.alert_repeat_interval),
        offline_confirm_polls=_positive("OFFLINE_CONFIRM_POLLS", base.offline_confirm_polls),
        report_interval=_positive("REPORT_INTERVAL", base.report_interval),
        offline_alert_after=_non_negative("OFFLINE_ALERT_AFTER", base.offline_alert_after),
        read_fail_alert_polls=_positive("READ_FAIL_ALERT_POLLS", base.read_fail_alert_polls),
        alert_confirm_polls=_positive("ALERT_CONFIRM_POLLS", base.alert_confirm_polls),
        report_times=_load_report_times(),
        report_all=_flag("REPORT_ALL", base.report_all),
        report_catchup=report_catchup,
    )


def _require_pair(first: str, second: str, label: str) -> tuple[str, str] | None:
    """Both keys set -> channel enabled; neither -> disabled; one of them -> error."""
    a, b = _env(first), _env(second)
    if a and b:
        return a, b
    if a or b:
        missing = second if a else first
        raise ValueError(f"Missing .env settings for {label}: {missing}")
    return None


def _load_thread_id() -> int | None:
    raw = _env("TELEGRAM_MESSAGE_THREAD_ID")
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"TELEGRAM_MESSAGE_THREAD_ID must be an integer, got: {raw!r}")
    if value <= 0:
        raise ValueError("TELEGRAM_MESSAGE_THREAD_ID must be greater than 0")
    return value


def _load_heartbeat_url() -> str | None:
    url = _env("HEARTBEAT_URL")
    if url is not None and not url.lower().startswith(("https://", "http://")):
        raise ValueError("HEARTBEAT_URL must start with https:// (or http://)")
    return url


def _load_sheet_url() -> str | None:
    url = _env("SHEET_URL")
    if url is not None and not url.lower().startswith("https://"):
        raise ValueError("SHEET_URL must start with https:// (LINE only accepts https links)")
    return url


def _load_sop_url() -> str | None:
    url = _env("SOP_URL")
    if url is not None and not url.lower().startswith("https://"):
        raise ValueError("SOP_URL must start with https://")
    return url


def _load_staff() -> dict[str, str]:
    """TELEGRAM_STAFF="123456789=พยาบาลวิชาชีพ;987654321=เภสัชกร" (user id -> position)."""
    raw = _env("TELEGRAM_STAFF")
    staff: dict[str, str] = {}
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        user_id, sep, position = part.partition("=")
        user_id, position = user_id.strip(), position.strip()
        if not sep or not user_id.isdigit() or not position:
            raise ValueError(
                "TELEGRAM_STAFF must look like 123456789=ตำแหน่ง;987654321=ตำแหน่ง, "
                f"got: {part!r}"
            )
        if "|" in position:
            raise ValueError(
                f"TELEGRAM_STAFF position must not contain '|': {position!r}"
            )
        staff[user_id] = position
    return staff


def _load_fixed_position(key: str) -> str:
    """Optional fixed position for an acknowledgement button. Must not contain '|'."""
    value = (_env(key) or "").strip()
    if "|" in value:
        raise ValueError(f"{key} must not contain '|': {value!r}")
    return value


def _load_ack() -> AckConfig:
    base = AckConfig()
    return AckConfig(
        enabled=_flag("ACK_ENABLED", base.enabled),
        suppress_repeat=_flag("ACK_SUPPRESS_REPEAT", base.suppress_repeat),
        resume_after=_positive("ACK_RESUME_AFTER", base.resume_after),
        pin=_flag("ACK_PIN", base.pin),
        unpin_on_end=_flag("ACK_UNPIN_ON_END", base.unpin_on_end),
        steps=_flag("STEP_ENABLED", base.steps),
        staff=_load_staff(),
        ack_position=_load_fixed_position("ACK_POSITION"),
        action_ack_position=_load_fixed_position("ACTION_ACK_POSITION"),
        board_after=_non_negative("BOARD_AFTER", base.board_after),
        board_repeat=_non_negative("BOARD_REPEAT", base.board_repeat),
    )


def load_settings() -> Settings:
    """Load .env (project root first, then default lookup) and validate required keys."""
    load_dotenv(ROOT_DIR / ".env")
    load_dotenv()  # does not override values already set

    required = {
        "TUYA_ACCESS_ID": os.getenv("TUYA_ACCESS_ID"),
        "TUYA_ACCESS_SECRET": os.getenv("TUYA_ACCESS_SECRET"),
        "TUYA_API_ENDPOINT": os.getenv("TUYA_API_ENDPOINT"),
    }
    missing = [key for key, value in required.items() if not value]
    if missing:
        raise ValueError("Missing .env settings: " + ", ".join(missing))

    line = _require_pair("LINE_CHANNEL_ACCESS_TOKEN", "LINE_GROUP_ID", "LINE")
    telegram = _require_pair("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "Telegram")
    if line is None and telegram is None:
        raise ValueError(
            "No notification channel configured. Set LINE_CHANNEL_ACCESS_TOKEN + "
            "LINE_GROUP_ID and/or TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID in .env."
        )

    thresholds = _load_thresholds()
    timing = _load_timing()

    return Settings(
        tuya_access_id=required["TUYA_ACCESS_ID"],
        tuya_access_secret=required["TUYA_ACCESS_SECRET"],
        tuya_api_endpoint=required["TUYA_API_ENDPOINT"],
        line_token=line[0] if line else None,
        line_group_id=line[1] if line else None,
        devices=load_devices(thresholds),
        thresholds=thresholds,
        timing=timing,
        datalog=load_datalog_config(),
        telegram_token=telegram[0] if telegram else None,
        telegram_chat_id=telegram[1] if telegram else None,
        telegram_thread_id=_load_thread_id(),
        heartbeat_url=_load_heartbeat_url(),
        heartbeat_interval=_positive("HEARTBEAT_INTERVAL", Settings.heartbeat_interval),
        ack=_load_ack(),
        sheet_url=_load_sheet_url(),
        sheet_link_all=_flag("SHEET_LINK_ALL", Settings.sheet_link_all),
        sop_url=_load_sop_url(),
    )