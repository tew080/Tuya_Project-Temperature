"""Main polling loop."""
from __future__ import annotations

import time
from pathlib import Path

from .alerts import process_device, send_connectivity
from .config import Settings
from .data_logger import create_logger
from .line_notifier import LineNotifier
from .models import DeviceState
from .notifier import MultiNotifier
from .telegram_notifier import TelegramNotifier
from .tuya_client import TuyaClient

# StopMonitor.bat สร้างไฟล์นี้เพื่อ shutdown แบบ graceful (flush ก่อนออก)
STOP_FLAG = Path("stop.flag")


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
    read_failed: set[str] = set()  # devices whose last read failed (for the recovery notice)
    consecutive_failures = 0
    MAX_CONSECUTIVE_FAILURES = 3

    for index, device in enumerate(settings.devices, start=1):
        limits = device.thresholds or settings.thresholds
        print(
            f"Device {index}: {device.name} | ID: {device.id} | "
            f"Range: {limits.temp_min:.1f}-{limits.temp_max:.1f} C | "
            f"Humidity max: {limits.hum_limit:.1f} %"
        )

    # ลบ stop flag ที่อาจค้างจากการ run ครั้งก่อน
    STOP_FLAG.unlink(missing_ok=True)
    print("Multi-device monitoring started. Press Ctrl+C to stop.")

    # [FIX] ใช้ try/finally เพื่อรับประกันว่า logger.flush() จะรันเสมอ
    # ไม่ว่าจะออกด้วย Ctrl+C, stop flag, หรือ exception ที่ไม่คาดคิด
    try:
        while True:
            # ── Graceful shutdown (StopMonitor.bat) ─────────────────────────────
            if STOP_FLAG.exists():
                STOP_FLAG.unlink(missing_ok=True)
                print("Stop flag detected — shutting down gracefully.")
                break

            # [FIX] บันทึกเวลาเริ่มรอบ เพื่อ compensate เวลาที่ใช้ poll + process
            # ทำให้ interval จริงสม่ำเสมอ ไม่ drift เรื่อยๆ
            cycle_start = time.monotonic()

            try:
                connectivity = []

                # Online (or unknown) devices first; confirmed-offline last.
                ordered = sorted(
                    settings.devices, key=lambda d: states[d.id].offline_polls > 0
                )

                success_count = 0
                for device in ordered:
                    snapshot = tuya.read_device(device.id)
                    if snapshot is None:
                        # Unknown state (API error): skip. Does not stop other devices.
                        if device.id not in read_failed:
                            read_failed.add(device.id)
                            print(f"Device read failed: {device.name} (skipped this cycle)")
                        continue
                    if device.id in read_failed:
                        read_failed.discard(device.id)
                        print(f"Device readable again: {device.name}")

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

                if success_count == 0:
                    consecutive_failures += 1
                    print(
                        f"No devices readable "
                        f"(failure {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})"
                    )
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        tuya.reconnect()
                        consecutive_failures = 0
                else:
                    consecutive_failures = 0

                send_connectivity(connectivity, logger)
                logger.flush()

                # Sleep เฉพาะเวลาที่เหลือของรอบ เพื่อให้ interval สม่ำเสมอ
                elapsed = time.monotonic() - cycle_start
                time.sleep(max(0.0, settings.timing.interval - elapsed))

            except KeyboardInterrupt:
                print("\nMonitoring stopped.")
                break

            except Exception as error:
                print("Monitoring Error:", error)
                tuya.reconnect()
                # Sleep เวลาที่เหลือหลัง error ด้วย เพื่อไม่ให้ hammer API
                elapsed = time.monotonic() - cycle_start
                try:
                    time.sleep(max(0.0, settings.timing.interval - elapsed))
                except KeyboardInterrupt:
                    print("\nMonitoring stopped.")
                    break

    finally:
        # รับประกันว่า flush รันเสมอ ไม่ว่าจะออกทางไหน
        print("Flushing pending log records...")
        try:
            logger.flush()
        except Exception as error:
            print("Final flush error (some records may be lost):", error)