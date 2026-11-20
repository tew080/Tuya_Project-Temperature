"""Alert / recovery / connectivity state machine, per device.

Only sends notifications for dangerous conditions (out-of-range temperature /
humidity and confirmed offline). Recoveries clear internal latches silently so
re-alerting works correctly when the problem returns. Periodic OK status
reports are disabled.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .config import Thresholds, Timing
from .data_logger import DataLogger
from .notifier import Notifier
from .models import Device, DeviceSnapshot, DeviceState, Reading

COLOR_LOW = "#175CD3"
COLOR_HIGH = "#B42318"
COLOR_HUMIDITY = "#B54708"
COLOR_OK = "#027A48"
COLOR_OFFLINE = "#475467"

TS_FORMAT = "%Y-%m-%d %H:%M:%S"
STATUS_OFFLINE = "OFFLINE"


@dataclass
class ConnectivityChange:
    """A device going ON/OFF (or a reminder that it is still OFF). Collected over one
    polling cycle; apply() runs after the change is recorded. Notifications for
    connectivity are intentionally silent in the current design (only Events log).
    """
    device: Device
    online: bool
    apply: Callable[[], None]
    event: str | None = None            # Events-log title; None for a periodic reminder
    reading: Reading | None = None


@dataclass
class _Event:
    """A notification-worthy dangerous change found in one poll. apply() updates the
    latch and runs only after the channel has accepted the message."""
    title: str
    color: str
    detail: str
    apply: Callable[[], None]


def reading_status(reading: Reading, limits: Thresholds) -> str:
    """Short status text for the data log: 'OK' or comma-separated violations."""
    flags = []
    if reading.temperature < limits.temp_min:
        flags.append("TEMP LOW")
    elif reading.temperature > limits.temp_max:
        flags.append("TEMP HIGH")
    if reading.humidity > limits.hum_limit:
        flags.append("HUMIDITY HIGH")
    return ", ".join(flags) or "OK"


def process_device(
    device: Device,
    state: DeviceState,
    snapshot: DeviceSnapshot,
    notifier: Notifier,
    limits: Thresholds,
    timing: Timing,
    logger: DataLogger,
    connectivity: list[ConnectivityChange],
    offline_reminder: list[float],
) -> None:
    """Handle one poll of one device.

    Only dangerous conditions generate notifications:
      - Temperature below temp_min
      - Temperature above temp_max
      - Humidity above hum_limit
      - Confirmed offline (handled via connectivity list + Events log)

    Latches change only after a successful send, so a failed push is retried.
    Recoveries clear latches silently (no notification) so the next violation
    will alert again. Values of an offline device are never evaluated.
    """
    if snapshot.online:
        _process_online(
            device, state, snapshot.reading, notifier, limits, logger, connectivity
        )
    else:
        _process_offline(device, state, timing, logger, connectivity, offline_reminder)


def send_connectivity(changes: list[ConnectivityChange], logger: DataLogger) -> None:
    """Apply ON/OFF changes and log them to Sheets. Notifications are silent by design."""
    for change in changes:
        change.apply()
        if change.event:
            logger.log_event(
                change.device, change.reading, change.event,
                "Connection restored" if change.online else "Connection lost",
            )


def _process_online(
    device, state, reading, notifier, limits, logger, connectivity
) -> None:
    temperature, humidity = reading
    print(
        f"{datetime.now().strftime(TS_FORMAT)} | {device.name} | ONLINE | "
        f"Temperature: {temperature:.1f} C | Humidity: {humidity:.1f} %"
    )

    events: list[_Event] = []

    def set_state(**changes) -> Callable[[], None]:
        return lambda: [setattr(state, key, value) for key, value in changes.items()]

    # Connectivity: back online after a notified outage
    state.offline_polls = 0
    if state.online is False:
        connectivity.append(ConnectivityChange(
            device, True, set_state(online=True, offline_since=None),
            event="DEVICE ONLINE", reading=reading,
        ))
    else:
        state.online = True
        state.offline_since = None  # short blip that was never notified

    logger.log_reading(device, reading, reading_status(reading, limits))

    range_text = f"Allowed range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C"

    # ── Temperature too low (dangerous) ───────────────────────────────────
    if temperature < limits.temp_min and not state.temp_low_alert:
        events.append(_Event(
            "TEMPERATURE TOO LOW", COLOR_LOW,
            f"Temperature is below {limits.temp_min:.1f} C. {range_text}",
            set_state(temp_low_alert=True),
        ))
    elif temperature >= limits.temp_min and state.temp_low_alert:
        # Recovery: clear latch silently so a future violation will alert again
        state.temp_low_alert = False

    # ── Temperature too high (dangerous) ──────────────────────────────────
    if temperature > limits.temp_max and not state.temp_high_alert:
        events.append(_Event(
            "TEMPERATURE TOO HIGH", COLOR_HIGH,
            f"Temperature exceeds {limits.temp_max:.1f} C. {range_text}",
            set_state(temp_high_alert=True),
        ))
    elif temperature <= limits.temp_max and state.temp_high_alert:
        state.temp_high_alert = False

    # ── Humidity too high (dangerous) ─────────────────────────────────────
    if humidity > limits.hum_limit and not state.hum_alert:
        events.append(_Event(
            "HUMIDITY TOO HIGH", COLOR_HUMIDITY,
            f"Humidity exceeds the limit of {limits.hum_limit:.1f} %.",
            set_state(hum_alert=True),
        ))
    elif humidity <= limits.hum_limit and state.hum_alert:
        state.hum_alert = False

    def deliver(title: str, color: str, detail: str, carried: list[_Event]) -> bool:
        if not notifier.send_flex(device, title, color, reading, detail, online=True):
            return False
        for event in carried:
            event.apply()
            logger.log_event(device, reading, event.title, event.detail)
        return True

    # Only send when there is at least one dangerous condition
    for event in events:
        deliver(event.title, event.color, event.detail, [event])


def _process_offline(device, state, timing, logger, connectivity, offline_reminder) -> None:
    if state.offline_since is None:
        state.offline_since = datetime.now()
    state.offline_polls += 1
    since = state.offline_since.strftime(TS_FORMAT)
    confirmed = (
        state.online is False or state.offline_polls >= timing.offline_confirm_polls
    )
    pending = (
        f" | confirming {state.offline_polls}/{timing.offline_confirm_polls}"
        if not confirmed
        else ""
    )
    print(
        f"{datetime.now().strftime(TS_FORMAT)} | {device.name} | OFFLINE since {since} | "
        f"cached cloud values ignored{pending}"
    )
    if not confirmed:
        return  # debounce: wait for confirmation before treating as offline

    logger.log_reading(device, None, STATUS_OFFLINE)

    if state.online is not False:
        def went_offline() -> None:
            state.online = False
            state.last_status_sent = time.monotonic()
            # Sync the shared timer so the next reminder is counted from this
            # offline event, preventing an immediate reminder on the next tick.
            offline_reminder[0] = time.monotonic()

        connectivity.append(
            ConnectivityChange(device, False, went_offline, event="DEVICE OFFLINE")
        )
        return

    # Periodic offline reminder (shared timer → all offline devices in one cycle)
    if time.monotonic() - offline_reminder[0] >= timing.status_interval:
        def reminded() -> None:
            offline_reminder[0] = time.monotonic()

        connectivity.append(ConnectivityChange(device, False, reminded))
