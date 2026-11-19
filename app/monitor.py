"""Main polling loop."""
from __future__ import annotations

import time

#from .alerts import process_device, send_connectivity
from .alerts import process_device
from .config import Settings
from .line_notifier import LineNotifier
from .models import DeviceState
from .data_logger import create_logger
from .tuya_client import TuyaClient


def run(settings: Settings) -> None:
    tuya = TuyaClient(
        settings.tuya_api_endpoint,
        settings.tuya_access_id,
        settings.tuya_access_secret,
    )
    notifier = LineNotifier(settings.line_token, settings.line_group_id)
    logger = create_logger(settings)

    print("Connecting to Tuya Cloud...")
    tuya.connect()
    print("Connected successfully!")
    logger.setup()  # never raises; monitoring continues if Sheets is unavailable
    print("LINE destination: Group chat")
    print(f"Configured devices: {len(settings.devices)}")

    states = {device.id: DeviceState() for device in settings.devices}

    offline_reminder = [time.monotonic()]

    for index, device in enumerate(settings.devices, start=1):
        print(f"Device {index}: {device.name} | ID: {device.id}")

    print("Multi-device monitoring started. Press Ctrl+C to stop.")

    while True:
        try:
            connectivity = []  # ON/OFF changes of this cycle, sent as one message below

            # Devices seen online (or not polled yet) first; those currently offline last.
            ordered = sorted(
                settings.devices, key=lambda device: states[device.id].offline_polls > 0
            )
            for device in ordered:
                snapshot = tuya.read_device(device.id)
                if snapshot is None:
                    # Unknown state (API error): skip. Does not stop other devices.
                    continue

                process_device(
                    device,
                    states[device.id],
                    snapshot,
                    notifier,
                    settings.thresholds,
                    settings.timing,
                    logger,
                    connectivity,
                    offline_reminder,
                )

            #send_connectivity(connectivity, notifier, logger)
            logger.flush()
            time.sleep(settings.timing.interval)

        except KeyboardInterrupt:
            print("\nMonitoring stopped.")
            break
        except Exception as error:
            print("Monitoring Error:", error)
            time.sleep(settings.timing.interval)

    try:
        logger.flush()  # best-effort final write
    except KeyboardInterrupt:
        pass