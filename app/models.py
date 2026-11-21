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
    """Per-device alert latches, connectivity state and report timer (mutable)."""
    temp_low_alert: bool = False
    temp_high_alert: bool = False
    hum_alert: bool = False
    last_status_sent: float = field(default_factory=time.monotonic)
    online: bool | None = None          # last *notified* connectivity; None = not known yet
    offline_polls: int = 0              # consecutive offline polls (debounce)
    offline_since: datetime | None = None
    last_report_sent: float = field(default_factory=time.monotonic)  # report timer, separate from alerts
    temp_low_since: datetime | None = None   # when the current alarm started
    temp_high_since: datetime | None = None
    hum_since: datetime | None = None