"""Alert / recovery / connectivity state machine, per device.

Behaviour:
- First time a value goes out of range → alert (phase "start"), sets latch and start time
- While still out of range → [ONGOING] re-alert every `timing.alert_repeat_interval` (default 5 min)
  with how long the alarm has lasted (phase "ongoing")
- When value returns to normal → [RECOVERED] message with the total duration (phase "end")
- Each alarm is an "episode"; notifiers use it to thread start/ongoing/recovered messages
- Periodic STATUS REPORT for devices inside their limits (own timer, phase "single")
- Offline handling remains silent in the chat (only Events log)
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

TAG_ONGOING = "[ONGOING]"
TAG_RECOVERED = "[RECOVERED]"


@dataclass
class ConnectivityChange:
    """A device going ON/OFF (or a reminder that it is still OFF).
    Notifications for connectivity are intentionally silent (only Events log).
    """
    device: Device
    online: bool
    apply: Callable[[], None]
    event: str | None = None
    reading: Reading | None = None


@dataclass
class _Event:
    """A notification-worthy change. apply() updates latches only after the
    channel accepts the message."""
    title: str
    color: str
    detail: str
    apply: Callable[[], None]
    precautions: bool = True      # False for recovery and status messages
    episode: str | None = None    # alarm this message belongs to
    phase: str = "single"         # start | ongoing | end | single


def _clock(moment: datetime | None) -> str:
    return moment.strftime("%H:%M:%S") if moment else "--:--:--"


def _elapsed(since: datetime | None) -> str:
    """Human-readable time since `since`, e.g. '6 min' or '1 h 5 min'."""
    if since is None:
        return "an unknown time"
    minutes = int((datetime.now() - since).total_seconds() // 60)
    if minutes < 1:
        return "less than 1 min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def _episode(device: Device, kind: str) -> str:
    return f"{device.id}:{kind}"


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
    """Handle one poll of one device."""
    if snapshot.online:
        _process_online(
            device, state, snapshot.reading, notifier, limits, timing, logger, connectivity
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
    device, state, reading, notifier, limits, timing, logger, connectivity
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
        state.offline_since = None

    logger.log_reading(device, reading, reading_status(reading, limits))

    range_text = f"Allowed range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C"
    now = time.monotonic()
    repeat_due = (now - state.last_status_sent) >= timing.alert_repeat_interval
    started = datetime.now()

    # ── Temperature too low ───────────────────────────────────────────────
    if temperature < limits.temp_min:
        if not state.temp_low_alert:
            events.append(_Event(
                f"TEMPERATURE TOO LOW (started {_clock(started)})", COLOR_LOW,
                f"Temperature is below {limits.temp_min:.1f} C. {range_text}",
                set_state(temp_low_alert=True, temp_low_since=started),
                episode=_episode(device, "temp_low"), phase="start",
            ))
        elif repeat_due:
            events.append(_Event(
                f"{TAG_ONGOING} TEMPERATURE TOO LOW (started {_clock(state.temp_low_since)})",
                COLOR_LOW,
                f"Still below {limits.temp_min:.1f} C for {_elapsed(state.temp_low_since)}. "
                f"{range_text}",
                lambda: None,
                episode=_episode(device, "temp_low"), phase="ongoing",
            ))
    elif state.temp_low_alert:
        events.append(_Event(
            f"{TAG_RECOVERED} TEMPERATURE LOW (started {_clock(state.temp_low_since)})", COLOR_OK,
            f"Back above the minimum limit after {_elapsed(state.temp_low_since)}.",
            set_state(temp_low_alert=False, temp_low_since=None),
            precautions=False, episode=_episode(device, "temp_low"), phase="end",
        ))

    # ── Temperature too high ──────────────────────────────────────────────
    if temperature > limits.temp_max:
        if not state.temp_high_alert:
            events.append(_Event(
                f"TEMPERATURE TOO HIGH (started {_clock(started)})", COLOR_HIGH,
                f"Temperature exceeds {limits.temp_max:.1f} C. {range_text}",
                set_state(temp_high_alert=True, temp_high_since=started),
                episode=_episode(device, "temp_high"), phase="start",
            ))
        elif repeat_due:
            events.append(_Event(
                f"{TAG_ONGOING} TEMPERATURE TOO HIGH (started {_clock(state.temp_high_since)})",
                COLOR_HIGH,
                f"Still above {limits.temp_max:.1f} C for {_elapsed(state.temp_high_since)}. "
                f"{range_text}",
                lambda: None,
                episode=_episode(device, "temp_high"), phase="ongoing",
            ))
    elif state.temp_high_alert:
        events.append(_Event(
            f"{TAG_RECOVERED} TEMPERATURE HIGH (started {_clock(state.temp_high_since)})", COLOR_OK,
            f"Back below the maximum limit after {_elapsed(state.temp_high_since)}.",
            set_state(temp_high_alert=False, temp_high_since=None),
            precautions=False, episode=_episode(device, "temp_high"), phase="end",
        ))

    # ── Humidity too high ─────────────────────────────────────────────────
    if humidity > limits.hum_limit:
        if not state.hum_alert:
            events.append(_Event(
                f"HUMIDITY TOO HIGH (started {_clock(started)})", COLOR_HUMIDITY,
                f"Humidity exceeds the limit of {limits.hum_limit:.1f} %.",
                set_state(hum_alert=True, hum_since=started),
                episode=_episode(device, "hum"), phase="start",
            ))
        elif repeat_due:
            events.append(_Event(
                f"{TAG_ONGOING} HUMIDITY TOO HIGH (started {_clock(state.hum_since)})",
                COLOR_HUMIDITY,
                f"Still above {limits.hum_limit:.1f} % for {_elapsed(state.hum_since)}.",
                lambda: None,
                episode=_episode(device, "hum"), phase="ongoing",
            ))
    elif state.hum_alert:
        events.append(_Event(
            f"{TAG_RECOVERED} HUMIDITY HIGH (started {_clock(state.hum_since)})", COLOR_OK,
            f"Back to the normal range after {_elapsed(state.hum_since)}.",
            set_state(hum_alert=False, hum_since=None),
            precautions=False, episode=_episode(device, "hum"), phase="end",
        ))

    def deliver(event: _Event) -> bool:
        if not notifier.send_flex(
            device, event.title, event.color, reading, event.detail, online=True,
            precautions=event.precautions, episode=event.episode, phase=event.phase,
        ):
            return False
        event.apply()
        logger.log_event(device, reading, event.title, event.detail)
        state.last_status_sent = time.monotonic()
        return True

    # Send one message per event (order: temp low → temp high → humidity)
    for event in events:
        deliver(event)

    # Periodic status report: only while the device is inside its limits.
    # Uses its own timer (last_report_sent), so repeat alerts are unaffected.
    in_range = (
        limits.temp_min <= temperature <= limits.temp_max
        and humidity <= limits.hum_limit
    )
    if in_range and now - state.last_report_sent >= timing.report_interval:
        detail = (
            f"Status normal. Allowed range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C, "
            f"humidity limit {limits.hum_limit:.1f} %."
        )
        if notifier.send_flex(
            device, "STATUS REPORT", COLOR_OK, reading, detail, online=True, precautions=False,
        ):
            state.last_report_sent = time.monotonic()
            logger.log_event(device, reading, "STATUS REPORT", detail)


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
        return

    logger.log_reading(device, None, STATUS_OFFLINE)

    if state.online is not False:
        def went_offline() -> None:
            state.online = False
            state.last_status_sent = time.monotonic()
            offline_reminder[0] = time.monotonic()

        connectivity.append(
            ConnectivityChange(device, False, went_offline, event="DEVICE OFFLINE")
        )
        return

    # Periodic offline reminder (shared timer)
    if time.monotonic() - offline_reminder[0] >= timing.status_interval:
        def reminded() -> None:
            offline_reminder[0] = time.monotonic()

        connectivity.append(ConnectivityChange(device, False, reminded))