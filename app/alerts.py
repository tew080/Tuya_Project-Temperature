"""Alert / recovery / connectivity state machine and periodic status report, per device."""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .config import Thresholds, Timing
from .data_logger import DataLogger
from .line_notifier import LineNotifier
from .models import Device, DeviceSnapshot, DeviceState, Reading

COLOR_LOW = "#175CD3"
COLOR_HIGH = "#B42318"
COLOR_HUMIDITY = "#B54708"
COLOR_OK = "#027A48"
COLOR_OFFLINE = "#475467"
COLOR_STATUS_BAD_TEMP = "#D92D20"
COLOR_STATUS_BAD_HUM = "#D97706"

TS_FORMAT = "%Y-%m-%d %H:%M:%S"
STATUS_OFFLINE = "OFFLINE"
REPORT_TITLE = "TEMPERATURE STATUS REPORT"


@dataclass
class ConnectivityChange:
    """A device going ON/OFF (or a reminder that it is still OFF). Collected over one
    polling cycle and sent as ONE LINE message; apply() runs after LINE accepts it."""
    device: Device
    online: bool
    apply: Callable[[], None]
    event: str | None = None            # Events-log title; None for a periodic reminder
    reading: Reading | None = None


@dataclass
class _Event:
    """A notification-worthy change found in one poll. apply() updates the latch
    and runs only after LINE has accepted the message that carries the event."""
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
    notifier: LineNotifier,
    limits: Thresholds,
    timing: Timing,
    logger: DataLogger,
    connectivity: list[ConnectivityChange],
    offline_reminder: list[float],
) -> None:
    """Handle one poll of one device.

    Latches (state.*) change only after LINE accepts the message, so a failed
    push is retried on the next cycle. Accepted alerts are also written to the
    Events log. Values of an offline device are never evaluated, shown or logged.
    Temperature/humidity changes: at most one LINE message per device per poll when
    a periodic status report is due (the report carries them).
    ON/OFF changes are not sent here: they are appended to `connectivity` and sent
    as one message for all devices by send_connectivity() at the end of the cycle.

    offline_reminder is a shared single-element list[float] created ONCE by the
    main loop (e.g. ``offline_reminder = [time.monotonic()]``) and passed to every
    process_device call every cycle.  Because all offline devices read and write the
    same element their periodic reminders always fall due in the same polling cycle,
    so send_connectivity() bundles them into ONE message instead of one per device.
    """
    if snapshot.online:
        _process_online(
            device, state, snapshot.reading, notifier, limits, timing, logger, connectivity
        )
    else:
        _process_offline(device, state, timing, logger, connectivity, offline_reminder)


def send_connectivity(
    changes: list[ConnectivityChange], notifier: LineNotifier, logger: DataLogger
) -> None:
    """ONE message for every device that went ON/OFF during the cycle: location, ID, ON/OFF."""
    if not changes:
        return
    rows = [(c.device.name, c.device.id, c.online) for c in changes]
    if not notifier.send_connectivity(rows):
        return  # nothing is latched: the same changes are found again next cycle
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

    # Connectivity: back online after a notified outage (retried until LINE accepts it)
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

    # Temperature too low / recovered
    if temperature < limits.temp_min and not state.temp_low_alert:
        events.append(_Event(
            "TEMPERATURE TOO LOW", COLOR_LOW,
            f"Temperature is below {limits.temp_min:.1f} C. {range_text}",
            set_state(temp_low_alert=True),
        ))
    elif temperature >= limits.temp_min and state.temp_low_alert:
        events.append(_Event(
            "TEMPERATURE RECOVERED", COLOR_OK,
            "Temperature has returned above the minimum limit.",
            set_state(temp_low_alert=False),
        ))

    # Temperature too high / recovered
    if temperature > limits.temp_max and not state.temp_high_alert:
        events.append(_Event(
            "TEMPERATURE TOO HIGH", COLOR_HIGH,
            f"Temperature exceeds {limits.temp_max:.1f} C. {range_text}",
            set_state(temp_high_alert=True),
        ))
    elif temperature <= limits.temp_max and state.temp_high_alert:
        events.append(_Event(
            "TEMPERATURE RECOVERED", COLOR_OK,
            "Temperature has returned below the maximum limit.",
            set_state(temp_high_alert=False),
        ))

    # Humidity too high / recovered
    if humidity > limits.hum_limit and not state.hum_alert:
        events.append(_Event(
            "HUMIDITY TOO HIGH", COLOR_HUMIDITY,
            f"Humidity exceeds the limit of {limits.hum_limit:.1f} %.",
            set_state(hum_alert=True),
        ))
    elif humidity <= limits.hum_limit and state.hum_alert:
        events.append(_Event(
            "HUMIDITY RECOVERED", COLOR_OK,
            "Humidity has returned to the normal range.",
            set_state(hum_alert=False),
        ))

    def deliver(title: str, color: str, detail: str, carried: list[_Event]) -> bool:
        if not notifier.send_flex(device, title, color, reading, detail, online=True):
            return False
        for event in carried:
            event.apply()
            logger.log_event(device, reading, event.title, event.detail)
        return True

    # Periodic status report: sent even if this device has abnormal readings.
    if time.monotonic() - state.last_status_sent >= timing.status_interval:
        status_detail = "All values are within the configured limits."
        status_color = COLOR_OK

        if temperature > limits.temp_max:
            status_detail = "Temperature is above the configured limit."
            status_color = COLOR_STATUS_BAD_TEMP
        elif temperature < limits.temp_min:
            status_detail = "Temperature is below the configured limit."
            status_color = COLOR_STATUS_BAD_TEMP
        elif humidity > limits.hum_limit:
            status_detail = "Humidity is above the configured limit."
            status_color = COLOR_STATUS_BAD_HUM

        # One message: the report, with this poll's changes listed under it.
        detail = status_detail + "".join(f"\n- {event.detail}" for event in events)
        if deliver(REPORT_TITLE, status_color, detail, events):
            state.last_status_sent = time.monotonic()
        return

    for event in events:  # no report due: one message per change, as before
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
        return  # debounce: wait for confirmation before alerting

    logger.log_reading(device, None, STATUS_OFFLINE)

    if state.online is not False:
        def went_offline() -> None:
            state.online = False
            state.last_status_sent = time.monotonic()
            # Sync the shared timer so the next reminder is counted from this
            # offline notification, preventing an immediate reminder on the
            # very next interval tick.
            offline_reminder[0] = time.monotonic()

        connectivity.append(
            ConnectivityChange(device, False, went_offline, event="DEVICE OFFLINE")
        )
        return

    # Reminder while the device stays offline.
    # Uses the SHARED offline_reminder timer (not per-device state.last_status_sent)
    # so that every offline device's reminder falls due in the same polling cycle
    # and send_connectivity() can bundle them all into ONE LINE message.
    if time.monotonic() - offline_reminder[0] >= timing.status_interval:
        def reminded() -> None:
            offline_reminder[0] = time.monotonic()   # advance shared timer once per batch

        connectivity.append(ConnectivityChange(device, False, reminded))