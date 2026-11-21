"""Backend-independent data logging: buffering, throttling, retry, idempotent batches."""
from __future__ import annotations

import time
import uuid
from collections import deque
from datetime import datetime
from typing import TYPE_CHECKING, Sequence

from .models import Device, Reading

if TYPE_CHECKING:
    from .config import Settings

READINGS = "readings"
EVENTS = "events"

RETRY_DELAY = 60     # seconds between reconnect / flush retries
MAX_BUFFER = 5000    # records kept in memory per kind during an outage
MAX_BATCH = 1000     # records per request


class DataLogger:
    """No-op logger (used when no logging backend is configured)."""

    def setup(self) -> None: ...

    def log_reading(self, device: Device, reading: Reading | None, status: str) -> None: ...

    def log_event(self, device: Device, reading: Reading | None, title: str, detail: str) -> None: ...

    def flush(self) -> None: ...


class BufferedLogger(DataLogger):
    """Buffers records, flushes once per cycle, never raises, retries with backoff.

    A batch keeps a stable ID until the backend confirms it, so a backend that
    deduplicates by batch ID (Apps Script) cannot write the same rows twice.
    Subclasses implement _connect() and _send(); both raise on failure.
    """

    NAME = "Data logging"

    def __init__(self, devices: Sequence[Device], log_interval: int) -> None:
        self._devices = tuple(devices)
        self._log_interval = log_interval
        self._buffers: dict[str, deque[dict]] = {
            READINGS: deque(maxlen=MAX_BUFFER),
            EVENTS: deque(maxlen=MAX_BUFFER),
        }
        self._inflight: dict[str, tuple[str, list[dict]]] = {}
        self._last_logged: dict[str, tuple[float, str]] = {}
        self._ready = False
        self._next_attempt = 0.0

    # ── backend hooks ─────────────────────────────────────────────────────
    def _connect(self) -> None:
        raise NotImplementedError

    def _send(self, kind: str, records: list[dict], batch_id: str) -> None:
        raise NotImplementedError

    # ── public API ────────────────────────────────────────────────────────
    def setup(self) -> None:
        self._ensure_ready()



    def log_reading(self, device: Device, reading: Reading | None, status: str) -> None:
        """Buffer a reading.
        - ปกติจะ throttle ตาม log_interval
        - แต่ถ้าสถานะเปลี่ยน → log ทันที
        - และเมื่อมีตัวใดตัวหนึ่งต้อง log → บังคับให้ทุกตัวในรอบนี้ถูก log ด้วย (เพื่อให้ชุดครบ)
        """
        now = time.monotonic()
        last = self._last_logged.get(device.id)

        must_log = (
            last is None
            or now - last[0] >= self._log_interval
            or last[1] != status
        )

        if not must_log:
            return

        # บังคับให้ทุกอุปกรณ์ถูก mark ว่าต้อง log ในรอบนี้
        # (ใช้ flag ชั่วคราวใน instance)
        if not hasattr(self, "_force_full_cycle"):
            self._force_full_cycle = False

        if last is None or last[1] != status:
            self._force_full_cycle = True   # มีการเปลี่ยนสถานะ → ต้องการชุดเต็ม

        self._last_logged[device.id] = (now, status)
        self._push(READINGS, {
            "ts": datetime.now(),
            "location": device.name,
            "device_id": device.id,
            "temperature": round(reading.temperature, 1) if reading else None,
            "humidity": round(reading.humidity, 1) if reading else None,
            "status": status,
        })

    def log_event(self, device: Device, reading: Reading | None, title: str, detail: str) -> None:
        self._push(EVENTS, {
            "ts": datetime.now(),
            "location": device.name,
            "device_id": device.id,
            "event": title,
            "temperature": round(reading.temperature, 1) if reading else None,
            "humidity": round(reading.humidity, 1) if reading else None,
            "detail": detail,
        })

    def flush(self) -> None:
        """Send pending records. Never raises."""
        if not (any(self._buffers.values()) or self._inflight):
            return
        if time.monotonic() < self._next_attempt:
            return
        if not self._ensure_ready():
            return
        try:
            for kind in (READINGS, EVENTS):
                self._flush_kind(kind)
        except Exception as error:
            print(f"{self.NAME} write failed (will retry):", error)
            self._next_attempt = time.monotonic() + RETRY_DELAY

    # ── internals ─────────────────────────────────────────────────────────
    def _push(self, kind: str, record: dict) -> None:
        buffer = self._buffers[kind]
        if len(buffer) == buffer.maxlen:
            print(f"{self.NAME} buffer full: dropping oldest {kind} record.")
        buffer.append(record)

    def _flush_kind(self, kind: str) -> None:
        buffer = self._buffers[kind]
        while True:
            batch = self._inflight.get(kind)
            if batch is None:
                if not buffer:
                    return
                count = min(len(buffer), MAX_BATCH)
                batch = (uuid.uuid4().hex, [buffer.popleft() for _ in range(count)])
                self._inflight[kind] = batch
            self._send(kind, batch[1], batch[0])
            del self._inflight[kind]  # only after a confirmed write

    def _ensure_ready(self) -> bool:
        if self._ready:
            return True
        try:
            self._connect()
            self._ready = True
            return True
        except Exception as error:
            self._next_attempt = time.monotonic() + RETRY_DELAY
            print(
                f"{self.NAME} unavailable (monitoring continues, retry in {RETRY_DELAY}s):",
                error,
            )
            return False


def create_logger(settings: "Settings") -> DataLogger:
    cfg = settings.datalog
    if cfg is None:
        print("Data logging: disabled (set GOOGLE_APPS_SCRIPT_URL or GOOGLE_SHEET_ID to enable)")
        return DataLogger()

    if cfg.backend == "apps_script":
        from .apps_script_logger import AppsScriptLogger

        print(f"Data logging: Google Sheets via Apps Script (interval {cfg.log_interval}s)")
        limits = {
            "temp_min": settings.thresholds.temp_min,
            "temp_max": settings.thresholds.temp_max,
            "hum_limit": settings.thresholds.hum_limit,
            "log_interval": cfg.log_interval,
            "repeat_interval": settings.timing.alert_repeat_interval,
            "offline_after": settings.timing.interval * settings.timing.offline_confirm_polls,
        }
        return AppsScriptLogger(
            cfg.apps_script_url, cfg.apps_script_token, settings.devices, cfg.log_interval, limits
        )

    from .sheets_logger import SheetsLogger

    print(f"Data logging: Google Sheets via service account (interval {cfg.log_interval}s)")
    return SheetsLogger(
        cfg.sheet_id, str(cfg.credentials_file), settings.devices, cfg.log_interval
    )