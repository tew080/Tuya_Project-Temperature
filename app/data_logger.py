"""Backend-independent data logging: local spool, throttling, retry, idempotent batches.

Every record is first written to a local SQLite file (data/spool.db) and only marked
"sent" after the backend confirmed the batch. A crash, reboot or a long Sheets outage
therefore loses nothing, and the file is a permanent local copy of all readings/events
(export with export_spool.py).
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from .models import Device, Reading

if TYPE_CHECKING:
    from .config import Settings

READINGS = "readings"
EVENTS = "events"

RETRY_DELAY = 60     # seconds between reconnect / flush retries
MAX_BATCH = 1000     # records per request (Apps Script MAX_ROWS must be >= this)
MAX_BATCHES_PER_FLUSH = 3  # per kind and cycle: a big backlog drains over several cycles

SPOOL_PATH = Path(__file__).resolve().parent.parent / "data" / "spool.db"
KEEP_SENT_DAYS = 400         # confirmed records older than this are purged from the spool
PURGE_EVERY = 6 * 3600       # seconds between purge runs
# Soft warning only (does not drop data): pending unsent rows above this are logged once per purge cycle.
PENDING_WARN = 5000


class _Spool:
    """Durable FIFO queue of records, per kind, with stable batch IDs."""

    def __init__(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(path), timeout=10)
            self._db.execute("PRAGMA journal_mode=WAL")
        except (OSError, sqlite3.Error) as error:
            print(f"Local spool unavailable ({error}); records are kept in memory only")
            self._db = sqlite3.connect(":memory:")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS records ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " kind TEXT NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL,"
            " batch_id TEXT, sent INTEGER NOT NULL DEFAULT 0)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_pending ON records (sent, kind)")
        self._db.commit()

    def add(self, kind: str, record: dict) -> None:
        payload = json.dumps({**record, "ts": record["ts"].isoformat()})
        self._db.execute(
            "INSERT INTO records (kind, payload, created) VALUES (?, ?, ?)",
            (kind, payload, datetime.now().isoformat(timespec="seconds")),
        )
        self._db.commit()

    def pending(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM records WHERE sent = 0").fetchone()[0]

    def next_batch(self, kind: str, limit: int) -> tuple[str, list[dict]] | None:
        """The unconfirmed batch of this kind (same ID as before, so the backend can
        deduplicate a retry), or a new one built from the oldest unsent records."""
        row = self._db.execute(
            "SELECT batch_id FROM records WHERE sent = 0 AND kind = ? AND batch_id IS NOT NULL"
            " ORDER BY id LIMIT 1", (kind,),
        ).fetchone()
        if row:
            batch_id = row[0]
        else:
            batch_id = uuid.uuid4().hex
            cursor = self._db.execute(
                "UPDATE records SET batch_id = ? WHERE id IN ("
                " SELECT id FROM records WHERE sent = 0 AND kind = ? AND batch_id IS NULL"
                " ORDER BY id LIMIT ?)", (batch_id, kind, limit),
            )
            self._db.commit()
            if cursor.rowcount == 0:
                return None
        rows = self._db.execute(
            "SELECT payload FROM records WHERE batch_id = ? AND sent = 0 ORDER BY id",
            (batch_id,),
        ).fetchall()
        records = []
        for (payload,) in rows:
            record = json.loads(payload)
            record["ts"] = datetime.fromisoformat(record["ts"])
            records.append(record)
        return batch_id, records

    def mark_sent(self, batch_id: str) -> None:
        self._db.execute("UPDATE records SET sent = 1 WHERE batch_id = ?", (batch_id,))
        self._db.commit()

    def purge(self) -> None:
        cutoff = (datetime.now() - timedelta(days=KEEP_SENT_DAYS)).isoformat(timespec="seconds")
        self._db.execute("DELETE FROM records WHERE sent = 1 AND created < ?", (cutoff,))
        self._db.commit()


class DataLogger:
    """No-op logger (used when no logging backend is configured)."""

    def setup(self) -> None: ...

    def log_reading(self, device: Device, reading: Reading | None, status: str) -> None: ...

    def log_event(self, device: Device, reading: Reading | None, title: str, detail: str) -> None: ...

    def flush(self) -> None: ...


class BufferedLogger(DataLogger):
    """Spools records to disk, flushes once per cycle, never raises, retries with backoff.

    A batch keeps a stable ID (also across restarts) until the backend confirms it, so
    a backend that deduplicates by batch ID (Apps Script) cannot write the same rows twice.
    Subclasses implement _connect() and _send(); both raise on failure.
    """

    NAME = "Data logging"

    def __init__(
        self, devices: Sequence[Device], log_interval: int, spool_path: Path = SPOOL_PATH
    ) -> None:
        self._devices = tuple(devices)
        self._log_interval = log_interval
        self._spool = _Spool(Path(spool_path))
        backlog = self._spool.pending()
        if backlog:
            print(f"Local spool: {backlog} unsent record(s) from a previous run will be sent")
        self._last_purge = time.monotonic()
        self._pending_warned = False  # True while backlog stays above PENDING_WARN
        self._last_logged: dict[str, tuple[float, str]] = {}
        self._ready = False
        self._next_attempt = 0.0
        self._write_failing = False  # True while writes fail (for the recovery notice)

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

        Throttled to log_interval per device; logs immediately on first reading
        or whenever the device's status changes (OK → TEMP HIGH, OFFLINE → OK, etc.)
        """
        now = time.monotonic()
        last = self._last_logged.get(device.id)

        must_log = (
            last is None           # first reading
            or now - last[0] >= self._log_interval   # throttle interval elapsed
            or last[1] != status   # status changed → log immediately
        )

        if not must_log:
            return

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
        self._maybe_purge()
        pending = self._spool_pending()
        if pending == 0:
            return
        # Warn early (not only on the 6 h purge tick) while the backend is down.
        if pending >= PENDING_WARN and not self._pending_warned:
            self._pending_warned = True
            print(
                f"Local spool backlog high: {pending} unsent record(s) "
                f"(logging backend may be down; data is kept, disk usage grows)"
            )
        if time.monotonic() < self._next_attempt:
            return
        if not self._ensure_ready():
            return
        try:
            for kind in (READINGS, EVENTS):
                self._flush_kind(kind)
        except Exception as error:
            self._write_failing = True
            print(f"{self.NAME} write failed (will retry):", error)
            self._next_attempt = time.monotonic() + RETRY_DELAY
            return
        if self._write_failing:
            self._write_failing = False
            print(f"{self.NAME} write recovered: buffered records sent")
        if self._pending_warned and self._spool_pending() < PENDING_WARN:
            self._pending_warned = False
            print(f"Local spool backlog recovered: {self._spool_pending()} unsent record(s) left")

    # ── internals ─────────────────────────────────────────────────────────
    def _push(self, kind: str, record: dict) -> None:
        try:
            self._spool.add(kind, record)
        except sqlite3.Error as error:
            print(f"Local spool write failed, record lost ({kind}): {error}")

    def _spool_pending(self) -> int:
        try:
            return self._spool.pending()
        except sqlite3.Error as error:
            print(f"Local spool read failed: {error}")
            return 0

    def _maybe_purge(self) -> None:
        if time.monotonic() - self._last_purge < PURGE_EVERY:
            return
        self._last_purge = time.monotonic()
        try:
            self._spool.purge()
        except sqlite3.Error as error:
            print(f"Local spool purge failed: {error}")
        try:
            pending = self._spool.pending()
        except sqlite3.Error:
            return
        if pending >= PENDING_WARN:
            if not self._pending_warned:
                self._pending_warned = True
                print(
                    f"Local spool backlog high: {pending} unsent record(s) "
                    f"(logging backend may be down; data is kept, disk usage grows)"
                )
        else:
            if self._pending_warned:
                self._pending_warned = False
                print(f"Local spool backlog recovered: {pending} unsent record(s) left")

    def _flush_kind(self, kind: str) -> None:
        for _ in range(MAX_BATCHES_PER_FLUSH):
            batch = self._spool.next_batch(kind, MAX_BATCH)
            if batch is None:
                return
            batch_id, records = batch
            self._send(kind, records, batch_id)
            self._spool.mark_sent(batch_id)  # only after a confirmed write

    def _ensure_ready(self) -> bool:
        if self._ready:
            return True
        try:
            self._connect()
            self._ready = True
            return True
        except Exception as error:
            self._write_failing = True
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