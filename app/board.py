"""Which alarms are running now: the input of the pinned summary message (Telegram)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Mapping

from .models import Device, DeviceState, Reading


@dataclass(frozen=True)
class Alarm:
    episode: str            # same id as in alerts.py: "<device id>:<kind>"
    device: Device
    kind: str               # temp_low | temp_high | hum | offline | read
    since: datetime
    reading: Reading | None  # latest values; None = offline / cannot read


def active_alarms(
    devices: Iterable[Device],
    states: Mapping[str, DeviceState],
    readings: Mapping[str, Reading | None],
) -> list[Alarm]:
    """Alarms whose first message was delivered and that have not recovered yet."""
    found: list[Alarm] = []
    for device in devices:
        state = states[device.id]
        latched = (
            ("temp_low", state.temp_low_alert, state.temp_low_since),
            ("temp_high", state.temp_high_alert, state.temp_high_since),
            ("hum", state.hum_alert, state.hum_since),
            ("offline", state.offline_alert_since is not None, state.offline_alert_since),
            ("read", state.read_fail_notified, state.read_fail_since),
        )
        for kind, active, since in latched:
            if active and since is not None:
                found.append(Alarm(
                    f"{device.id}:{kind}", device, kind, since, readings.get(device.id),
                ))
    return found
