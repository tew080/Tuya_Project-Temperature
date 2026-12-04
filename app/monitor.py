"""Main polling loop."""
from __future__ import annotations

import time

from .ack_store import AckStore
from .board import active_alarms
from .alerts import (
    process_device, process_read_failure, process_read_ok, send_connectivity,
)
from .config import ROOT_DIR, Settings
from .data_logger import create_logger
from .health import Heartbeat
from .line_notifier import LineNotifier
from .notifier import MultiNotifier
from .state_store import StateStore
from .telegram_notifier import TelegramNotifier
from .tuya_client import TuyaClient

# StopMonitor.bat creates this file to request a graceful shutdown (flush before exit).
STOP_FLAG = ROOT_DIR / "stop.flag"
STATE_FILE = ROOT_DIR / "data" / "state.json"
MAX_CONSECUTIVE_FAILURES = 3
CONNECT_RETRY_DELAY = 30


def _sleep(seconds: float) -> bool:
    """Sleep in 1 s steps so the stop flag is noticed quickly. True = stop requested."""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if STOP_FLAG.exists():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(1.0, remaining))


def _connect_with_retry(tuya: TuyaClient) -> bool:
    """Keep trying until Tuya accepts the credentials (e.g. the PC booted before the
    network was ready). Returns False only if a stop was requested meanwhile."""
    while True:
        if tuya.connect():
            return True
        print(f"Tuya connect failed (retry in {CONNECT_RETRY_DELAY}s)")
        if _sleep(CONNECT_RETRY_DELAY):
            return False


def run(settings: Settings) -> None:
    tuya = TuyaClient(
        settings.tuya_api_endpoint,
        settings.tuya_access_id,
        settings.tuya_access_secret,
    )
    ack_store = AckStore(settings.ack)
    channels = []
    if settings.line_token and settings.line_group_id:
        channels.append(LineNotifier(
            settings.line_token, settings.line_group_id,
            settings.sheet_url, settings.sheet_link_all,
        ))

    telegram: TelegramNotifier | None = None
    if settings.telegram_token and settings.telegram_chat_id:
        telegram = TelegramNotifier(
            settings.telegram_token, settings.telegram_chat_id,
            settings.telegram_thread_id, ack_store,
            settings.sheet_url, settings.sheet_link_all,
            sop_url=settings.sop_url,
        )
        channels.append(telegram)

    notifier = MultiNotifier(channels, ack_store)
    logger = create_logger(settings)
    heartbeat = Heartbeat(settings.heartbeat_url, settings.heartbeat_interval)
    store = StateStore(STATE_FILE)
    states = store.load(device.id for device in settings.devices)

    STOP_FLAG.unlink(missing_ok=True)  # leftover from a previous run

    try:
        print("Connecting to Tuya Cloud...")
        if not _connect_with_retry(tuya):
            print("Stop flag detected while connecting - exiting.")
            STOP_FLAG.unlink(missing_ok=True)
            return
        print("Connected successfully!")
        logger.setup()  # never raises; monitoring continues if Sheets is unavailable

        if telegram is not None:
            telegram.start()  # background thread: answers the guide button within seconds

        if settings.line_token:
            print("LINE destination: Group chat")
        if settings.telegram_token:
            print("Telegram destination: Chat " + str(settings.telegram_chat_id))
        if settings.heartbeat_url:
            print("Heartbeat: enabled")
        if settings.sheet_url:
            print(f"Sheet link: on ({'all messages' if settings.sheet_link_all else 'alerts only'})")
        if settings.telegram_token and settings.sop_url:
            print("SOP link: on")
        ack = settings.ack
        if ack.enabled:
            print(
                f"Acknowledge button: on | suppress repeats: "
                f"{f'{ack.resume_after}s' if ack.suppress_repeat else 'off'} | "
                f"pin: {'on' if ack.pin else 'off'} | staff registered: {len(ack.staff)}"
            )
            if ack.ack_position:
                print(f"ACK position (fixed): {ack.ack_position}")
            if ack.action_ack_position:
                print(f"Action-ACK position (fixed): {ack.action_ack_position}")
        print(f"Step checklist buttons: {'on' if ack.steps else 'off'}")
        if telegram is not None:
            print(
                f"Pinned summary: after {ack.board_after}s, repeat {ack.board_repeat}s"
                if ack.board_after else "Pinned summary: off"
            )
        print(f"Configured devices: {len(settings.devices)}")
        timing = settings.timing
        schedule = (
            "at " + ", ".join(t.strftime("%H:%M") for t in timing.report_times)
            if timing.report_times else f"every {timing.report_interval}s"
        )
        print(
            f"Status report: {schedule} | "
            f"{'all devices' if timing.report_all else 'normal devices only'}"
        )

        offline_reminder = [time.monotonic()]
        read_failed: set[str] = set()  # devices whose last read failed (for the recovery notice)
        consecutive_failures = 0
        readings = {}  # device id -> latest values (None = offline / unreadable)

        for index, device in enumerate(settings.devices, start=1):
            limits = device.thresholds or settings.thresholds
            print(
                f"Device {index}: {device.name} | ID: {device.id} | "
                f"Range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C | "
                f"Humidity max: {limits.hum_limit:.1f} %"
            )

        print("Multi-device monitoring started. Press Ctrl+C to stop.")

        while True:
            if STOP_FLAG.exists():
                STOP_FLAG.unlink(missing_ok=True)
                print("Stop flag detected - shutting down gracefully.")
                break

            cycle_start = time.monotonic()  # compensates poll+process time: no drift

            try:
                connectivity = []

                # Online (or unknown) devices first; confirmed-offline last.
                ordered = sorted(
                    settings.devices, key=lambda d: states[d.id].offline_polls > 0
                )

                success_count = 0
                for device in ordered:
                    state = states[device.id]
                    try:  # one broken device must never stop the others
                        try:
                            snapshot = tuya.read_device(device.id)
                        except Exception as error:  # treated like an API failure
                            print(f"Device read error [{device.name}]: {error!r}")
                            snapshot = None
                        readings[device.id] = snapshot.reading if snapshot else None
                        if snapshot is None:
                            # Unknown state (API error): escalate after several polls.
                            if device.id not in read_failed:
                                read_failed.add(device.id)
                                print(f"Device read failed: {device.name} (skipped this cycle)")
                            process_read_failure(
                                device, state, notifier, settings.timing, logger
                            )
                            continue
                        if device.id in read_failed:
                            read_failed.discard(device.id)
                            print(f"Device readable again: {device.name}")
                        process_read_ok(device, state, snapshot, notifier, logger)

                        success_count += 1
                        process_device(
                            device,
                            state,
                            snapshot,
                            notifier,
                            device.thresholds or settings.thresholds,
                            settings.timing,
                            logger,
                            connectivity,
                            offline_reminder,
                        )
                    except Exception as error:
                        print(f"Device error [{device.name}]: {error!r}")

                if success_count == 0:
                    consecutive_failures += 1
                    print(
                        f"No devices readable "
                        f"(failure {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})"
                    )
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        tuya.reconnect(force=True)
                        consecutive_failures = 0
                else:
                    consecutive_failures = 0

                for done in ack_store.drain():  # acknowledgements -> Events sheet
                    logger.log_event(done.device, done.reading, "ACKNOWLEDGED", done.detail)
                for step in ack_store.drain_steps():  # ticked guide steps -> Events sheet (sheet "Action")
                    logger.log_event(step.device, step.reading, "STEP_DONE", step.detail)
                for aack in ack_store.drain_action_acks():  # รับทราบผลดำเนินการ -> Events / Ack
                    logger.log_event(
                        aack.device, aack.reading, "ACTION_ACKNOWLEDGED", aack.detail
                    )
                if telegram is not None:  # pinned summary of long-running alarms
                    try:
                        telegram.update_board(
                            active_alarms(settings.devices, states, readings)
                        )
                    except Exception as error:
                        print(f"Summary message error: {type(error).__name__}")
                send_connectivity(connectivity, logger)
                logger.flush()
                notifier.retry_pending()
                store.save(states)
                if success_count > 0:
                    heartbeat.ping()  # silence here = external service raises the alarm

            except Exception as error:
                print("Monitoring Error:", error)
                tuya.reconnect(force=True)

            if _sleep(settings.timing.interval - (time.monotonic() - cycle_start)):
                STOP_FLAG.unlink(missing_ok=True)
                print("Stop flag detected - shutting down gracefully.")
                break

    except KeyboardInterrupt:
        print("\nMonitoring stopped.")

    finally:
        if telegram is not None:
            telegram.stop()
        print("Flushing pending log records...")
        try:
            for done in ack_store.drain():
                logger.log_event(done.device, done.reading, "ACKNOWLEDGED", done.detail)
            for step in ack_store.drain_steps():
                logger.log_event(step.device, step.reading, "STEP_DONE", step.detail)
            for aack in ack_store.drain_action_acks():
                logger.log_event(
                    aack.device, aack.reading, "ACTION_ACKNOWLEDGED", aack.detail
                )
            logger.flush()
        except Exception as error:
            print("Final flush error (records stay in the local spool):", error)
        try:
            store.save(states)
        except Exception as error:
            print("Final state save error:", error)