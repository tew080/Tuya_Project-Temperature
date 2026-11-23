"""Alert / recovery / connectivity state machine, per device.

Behaviour:
- Value goes out of range → alert (phase "start") once it stays out of range for
  `timing.alert_confirm_polls` polls (default 1); the start time is the FIRST time it
  was seen out of range, even if the message needed several retries to get through
- While still out of range → [ONGOING] re-alert every `timing.alert_repeat_interval`
  (own timer per alarm kind) with how long the alarm has lasted (phase "ongoing")
- When value returns to normal → [RECOVERED] message with the total duration (phase "end")
- Each alarm is an "episode"; notifiers use it to thread start/ongoing/recovered messages
- Periodic STATUS REPORT (own timer, phase "single"). Two schedules:
  * `timing.report_times` set (REPORT_TIMES=08:00,14:00,20:00): fixed clock times, one
    report per time, still sent up to `timing.report_catchup` seconds late
  * otherwise every `timing.report_interval` seconds
  `timing.report_all` False: only devices inside their limits; True: every device
  (out of range and confirmed offline too)
- Sensor OFFLINE longer than `timing.offline_alert_after` → one DEVICE OFFLINE alert,
  then [RECOVERED] DEVICE ONLINE (short blips stay silent, only the Events log)
- Sensor cannot be READ (cloud/API error) for `timing.read_fail_alert_polls` polls →
  one CANNOT READ DEVICE alert, then [RECOVERED]
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta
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
    Chat notifications for short connectivity changes are intentionally silent
    (only Events log); long outages are announced by the OFFLINE alert below.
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
    kind: str | None = None       # alarm kind: owns the repeat timer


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
        _process_offline(
            device, state, notifier, limits, timing, logger, connectivity, offline_reminder
        )


def send_connectivity(changes: list[ConnectivityChange], logger: DataLogger) -> None:
    """Apply ON/OFF changes and log them to Sheets."""
    for change in changes:
        change.apply()
        if change.event:
            logger.log_event(
                change.device, change.reading, change.event,
                "Connection restored" if change.online else "Connection lost",
            )


# ── periodic status report ────────────────────────────────────────────────────

def _latest_slot(timing: Timing, now: datetime) -> datetime:
    """Most recent scheduled report time that is <= now (report_times is sorted)."""
    today = [
        slot for slot in (datetime.combine(now.date(), t) for t in timing.report_times)
        if slot <= now
    ]
    if today:
        return today[-1]
    yesterday = now.date() - timedelta(days=1)
    return datetime.combine(yesterday, timing.report_times[-1])


def _report_due(state: DeviceState, timing: Timing) -> tuple[bool, datetime | None]:
    """(due, slot). slot is the scheduled time being reported (None in interval mode)."""
    if not timing.report_times:
        return time.monotonic() - state.last_report_sent >= timing.report_interval, None
    now = datetime.now()
    slot = _latest_slot(timing, now)
    if state.last_report_slot is not None and state.last_report_slot >= slot:
        return False, None  # this slot was already delivered
    if (now - slot).total_seconds() > timing.report_catchup:
        return False, None  # missed it by too much: wait for the next slot
    return True, slot


def _maybe_send_report(
    device: Device, state: DeviceState, reading: Reading | None, online: bool,
    notifier: Notifier, limits: Thresholds, timing: Timing, logger: DataLogger,
) -> None:
    """Send the periodic STATUS REPORT when due.
    reading is None for a confirmed-offline device."""
    if reading is not None:
        status = reading_status(reading, limits)
        normal = status == "OK"
    else:
        status, normal = STATUS_OFFLINE, False
    if not normal and not timing.report_all:
        return  # default: only devices inside their limits
    due, slot = _report_due(state, timing)
    if not due:
        return

    range_text = (
        f"Allowed range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C, "
        f"humidity limit {limits.hum_limit:.1f} %."
    )
    if reading is None:
        title, color = "STATUS REPORT (OFFLINE)", COLOR_OFFLINE
        detail = (
            f"No signal from the sensor for {_elapsed(state.offline_since)}. "
            f"Temperature is NOT being monitored. {range_text}"
        )
    elif normal:
        title, color = "STATUS REPORT", COLOR_OK
        detail = f"Status normal. {range_text}"
    else:
        title = f"STATUS REPORT ({status})"
        color = (
            COLOR_LOW if "TEMP LOW" in status
            else COLOR_HIGH if "TEMP HIGH" in status
            else COLOR_HUMIDITY
        )
        detail = f"Out of range: {status}. {range_text}"

    if notifier.send_flex(
        device, title, color, reading, detail, online=online, precautions=False,
    ):
        state.last_report_sent = time.monotonic()
        if slot is not None:
            state.last_report_slot = slot
        logger.log_event(device, reading, title, detail)


# ── API read failures (state unknown) ─────────────────────────────────────────

def process_read_failure(
    device: Device, state: DeviceState, notifier: Notifier, timing: Timing, logger: DataLogger
) -> None:
    """The cloud call failed (API error, expired subscription, no internet...).
    Nothing is known about the sensor, so escalate after several failed polls."""
    state.read_fail_polls += 1
    if state.read_fail_since is None:
        state.read_fail_since = datetime.now()
    if state.read_fail_notified or state.read_fail_polls < timing.read_fail_alert_polls:
        return
    title = f"CANNOT READ DEVICE (since {_clock(state.read_fail_since)})"
    detail = (
        f"No valid data from Tuya Cloud for {_elapsed(state.read_fail_since)} "
        f"({state.read_fail_polls} polls). Possible causes: internet down, Tuya API "
        "error / expired subscription or permission. Temperature is NOT being monitored."
    )
    if notifier.send_flex(
        device, title, COLOR_OFFLINE, None, detail, online=False,
        precautions=True, episode=_episode(device, "read"), phase="start",
    ):
        state.read_fail_notified = True
        logger.log_event(device, None, title, detail)


def process_read_ok(
    device: Device, state: DeviceState, snapshot: DeviceSnapshot,
    notifier: Notifier, logger: DataLogger,
) -> None:
    if not state.read_fail_notified:
        state.read_fail_polls = 0
        state.read_fail_since = None
        return
    title = f"{TAG_RECOVERED} DEVICE READABLE AGAIN"
    detail = f"Data from Tuya Cloud is available again after {_elapsed(state.read_fail_since)}."
    if notifier.send_flex(
        device, title, COLOR_OK, snapshot.reading, detail, online=snapshot.online,
        precautions=False, episode=_episode(device, "read"), phase="end",
    ):
        state.read_fail_polls = 0
        state.read_fail_since = None
        state.read_fail_notified = False
        logger.log_event(device, snapshot.reading, title, detail)


# ── online path ───────────────────────────────────────────────────────────────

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
    offline_started = state.offline_alert_since or state.offline_since
    state.offline_polls = 0
    if state.online is False:
        connectivity.append(ConnectivityChange(
            device, True, set_state(online=True, offline_since=None),
            event="DEVICE ONLINE", reading=reading,
        ))
    else:
        state.online = True
        state.offline_since = None

    # An OFFLINE alert was delivered earlier → announce the recovery
    if state.offline_alert_since is not None:
        events.append(_Event(
            f"{TAG_RECOVERED} DEVICE ONLINE (offline since {_clock(offline_started)})",
            COLOR_OK,
            f"Connection restored after {_elapsed(offline_started)}.",
            set_state(offline_alert_since=None),
            precautions=False, episode=_episode(device, "offline"), phase="end",
        ))

    logger.log_reading(device, reading, reading_status(reading, limits))

    range_text = f"Allowed range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C"
    now = time.monotonic()

    def repeat_due(kind: str) -> bool:
        last = state.last_alert.get(kind)
        return last is None or (now - last) >= timing.alert_repeat_interval

    def evaluate(
        kind: str, violated: bool, alert_attr: str, since_attr: str, name: str, color: str,
        start_detail: str, ongoing_detail: Callable[[str], str],
        recover_name: str, recover_detail: Callable[[str], str],
    ) -> None:
        latched = getattr(state, alert_attr)
        since = getattr(state, since_attr)
        episode = _episode(device, kind)
        if violated:
            if not latched:
                first_seen, count = state.pending.get(kind, (datetime.now(), 0))
                state.pending[kind] = (first_seen, count + 1)
                if count + 1 >= timing.alert_confirm_polls:
                    def start_apply(first_seen=first_seen) -> None:
                        setattr(state, alert_attr, True)
                        setattr(state, since_attr, first_seen)
                        state.pending.pop(kind, None)
                    events.append(_Event(
                        f"{name} (started {_clock(first_seen)})", color, start_detail,
                        start_apply, episode=episode, phase="start", kind=kind,
                    ))
            elif repeat_due(kind):
                events.append(_Event(
                    f"{TAG_ONGOING} {name} (started {_clock(since)})", color,
                    ongoing_detail(_elapsed(since)), lambda: None,
                    episode=episode, phase="ongoing", kind=kind,
                ))
        else:
            state.pending.pop(kind, None)  # a short blip that never latched: forget it
            if latched:
                events.append(_Event(
                    f"{TAG_RECOVERED} {recover_name} (started {_clock(since)})", COLOR_OK,
                    recover_detail(_elapsed(since)),
                    set_state(**{alert_attr: False, since_attr: None}),
                    precautions=False, episode=episode, phase="end", kind=kind,
                ))

    # Order: temp low → temp high → humidity
    evaluate(
        "temp_low", temperature < limits.temp_min, "temp_low_alert", "temp_low_since",
        "TEMPERATURE TOO LOW", COLOR_LOW,
        f"Temperature is below {limits.temp_min:.1f} C. {range_text}",
        lambda el: f"Still below {limits.temp_min:.1f} C for {el}. {range_text}",
        "TEMPERATURE LOW",
        lambda el: f"Back above the minimum limit after {el}.",
    )
    evaluate(
        "temp_high", temperature > limits.temp_max, "temp_high_alert", "temp_high_since",
        "TEMPERATURE TOO HIGH", COLOR_HIGH,
        f"Temperature exceeds {limits.temp_max:.1f} C. {range_text}",
        lambda el: f"Still above {limits.temp_max:.1f} C for {el}. {range_text}",
        "TEMPERATURE HIGH",
        lambda el: f"Back below the maximum limit after {el}.",
    )
    evaluate(
        "hum", humidity > limits.hum_limit, "hum_alert", "hum_since",
        "HUMIDITY TOO HIGH", COLOR_HUMIDITY,
        f"Humidity exceeds the limit of {limits.hum_limit:.1f} %.",
        lambda el: f"Still above {limits.hum_limit:.1f} % for {el}.",
        "HUMIDITY HIGH",
        lambda el: f"Back to the normal range after {el}.",
    )

    def deliver(event: _Event) -> bool:
        if not notifier.send_flex(
            device, event.title, event.color, reading, event.detail, online=True,
            precautions=event.precautions, episode=event.episode, phase=event.phase,
        ):
            return False
        event.apply()
        logger.log_event(device, reading, event.title, event.detail)
        if event.kind:
            state.last_alert[event.kind] = time.monotonic()
        return True

    for event in events:
        deliver(event)

    # Periodic status report (normal devices only, or all devices when REPORT_ALL=1).
    _maybe_send_report(device, state, reading, True, notifier, limits, timing, logger)


# ── offline path ──────────────────────────────────────────────────────────────

def _process_offline(
    device, state, notifier, limits, timing, logger, connectivity, offline_reminder
) -> None:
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

    # Long outage → one real notification (short blips stay silent).
    if (
        timing.offline_alert_after > 0
        and state.offline_alert_since is None
        and (datetime.now() - state.offline_since).total_seconds() >= timing.offline_alert_after
    ):
        offline_since = state.offline_since
        title = f"DEVICE OFFLINE (since {_clock(offline_since)})"
        detail = (
            f"No signal from the sensor for {_elapsed(offline_since)}. Check power, Wi-Fi "
            "and the sensor battery. Temperature is NOT being monitored."
        )
        if notifier.send_flex(
            device, title, COLOR_OFFLINE, None, detail, online=False,
            precautions=True, episode=_episode(device, "offline"), phase="start",
        ):
            state.offline_alert_since = offline_since
            logger.log_event(device, None, title, detail)

    # Scheduled/periodic report for a confirmed-offline device (only with REPORT_ALL=1)
    _maybe_send_report(device, state, None, False, notifier, limits, timing, logger)

    # Periodic offline reminder (shared timer)
    if time.monotonic() - offline_reminder[0] >= timing.status_interval:
        def reminded() -> None:
            offline_reminder[0] = time.monotonic()

        connectivity.append(ConnectivityChange(device, False, reminded))