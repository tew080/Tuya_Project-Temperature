"""Plain data containers shared across modules."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from .config import Thresholds


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    thresholds: Thresholds | None = None  # per-device override; None = global limits


class Reading(NamedTuple):
    temperature: float  # °C
    humidity: float     # %RH


@dataclass(frozen=True)
class DeviceSnapshot:
    """One poll result. reading is None when the device is offline: Tuya Cloud keeps
    returning the last cached values for an offline device, so they are never used."""
    online: bool
    reading: Reading | None


@dataclass
class DeviceState:
    """Per-device alert latches, connectivity state and timers (mutable).

    Fields in state_store.PERSISTED_* survive a restart (data/state.json).
    """
    temp_low_alert: bool = False
    temp_high_alert: bool = False
    hum_alert: bool = False
    last_status_sent: float = field(default_factory=time.monotonic)
    online: bool | None = None          # last *notified* connectivity; None = not known yet
    offline_polls: int = 0              # consecutive offline polls (debounce)
    offline_since: datetime | None = None
    last_report_sent: float = field(default_factory=time.monotonic)  # report timer, separate from alerts
    # Scheduled reports (REPORT_TIMES): the clock slot last delivered. Persisted so a
    # restart does not repeat a slot that was already sent.
    last_report_slot: datetime | None = None
    temp_low_since: datetime | None = None   # when the current alarm started
    temp_high_since: datetime | None = None
    hum_since: datetime | None = None
    # ── added for robustness ──────────────────────────────────────────────
    offline_alert_since: datetime | None = None  # set once an OFFLINE alert was delivered
    read_fail_polls: int = 0                     # consecutive polls where the API read failed
    read_fail_since: datetime | None = None
    read_fail_notified: bool = False
    # per alarm kind: monotonic time of the last delivered message (own repeat timer)
    last_alert: dict[str, float] = field(default_factory=dict)
    # per alarm kind: (first time seen out of range, consecutive polls) before the alert latches
    pending: dict[str, tuple[datetime, int]] = field(default_factory=dict)