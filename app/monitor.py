"""Main polling loop."""
from __future__ import annotations

import time

from .alerts import process_device, send_connectivity
from .config import Settings
from .line_notifier import LineNotifier
from .notifier import MultiNotifier
from .telegram_notifier import TelegramNotifier
from .models import DeviceState
from .data_logger import create_logger
from .tuya_client import TuyaClient


def run(settings: Settings) -> None:
    tuya = TuyaClient(
        settings.tuya_api_endpoint,
        settings.tuya_access_id,
        settings.tuya_access_secret,
    )
    channels = []
    if settings.line_token and settings.line_group_id:
        channels.append(LineNotifier(settings.line_token, settings.line_group_id))
    if settings.telegram_token and settings.telegram_chat_id:
        channels.append(TelegramNotifier(
            settings.telegram_token, settings.telegram_chat_id, settings.telegram_thread_id
        ))
    notifier = MultiNotifier(channels)
    logger = create_logger(settings)

    print("Connecting to Tuya Cloud...")
    tuya.connect()
    print("Connected successfully!")
    logger.setup()  # never raises; monitoring continues if Sheets is unavailable
    if settings.line_token:
        print("LINE destination: Group chat")
    if settings.telegram_token:
        print("Telegram destination: Chat " + str(settings.telegram_chat_id))
    print(f"Configured devices: {len(settings.devices)}")

    states = {device.id: DeviceState() for device in settings.devices}
    offline_reminder = [time.monotonic()]
    consecutive_failures = 0
    MAX_CONSECUTIVE_FAILURES = 3   # ถ้า fail ติดกัน 3 รอบ → force reconnect

    for index, device in enumerate(settings.devices, start=1):
        limits = device.thresholds or settings.thresholds
        print(
            f"Device {index}: {device.name} | ID: {device.id} | "
            f"Range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C | "
            f"Humidity max: {limits.hum_limit:.1f} %"
        )

    print("Multi-device monitoring started. Press Ctrl+C to stop.")

    while True:
        try:
            connectivity = []

            # Devices seen online (or not polled yet) first; those currently offline last.
            ordered = sorted(
                settings.devices, key=lambda device: states[device.id].offline_polls > 0
            )

            success_count = 0
            for device in ordered:
                snapshot = tuya.read_device(device.id)
                if snapshot is None:
                    # Unknown state (API error): skip. Does not stop other devices.
                    continue

                success_count += 1
                process_device(
                    device,
                    states[device.id],
                    snapshot,
                    notifier,
                    device.thresholds or settings.thresholds,
                    settings.timing,
                    logger,
                    connectivity,
                    offline_reminder,
                )

            # ถ้าอ่านอุปกรณ์ไม่ได้เลยติดกันหลายรอบ → พยายาม reconnect
            if success_count == 0:
                consecutive_failures += 1
                print(f"No devices readable (failure {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    tuya.reconnect()
                    consecutive_failures = 0
            else:
                consecutive_failures = 0

            if hasattr(logger, "_force_full_cycle"):
                logger._force_full_cycle = False

            send_connectivity(connectivity, logger)
            logger.flush()
            time.sleep(settings.timing.interval)

        except KeyboardInterrupt:
            print("\nMonitoring stopped.")
            break
        except Exception as error:
            print("Monitoring Error:", error)
            # พยายาม reconnect เมื่อเกิด error ใหญ่
            tuya.reconnect()
            time.sleep(settings.timing.interval)

    try:
        logger.flush()  # best-effort final write
    except KeyboardInterrupt:
        pass