"""Tuya Cloud access: connect, read online status and T307 temperature/humidity."""
from __future__ import annotations

from tuya_connector import TuyaOpenAPI

from .models import DeviceSnapshot, Reading

TOKEN_INVALID_CODE = 1010


class TuyaClient:
    def __init__(self, endpoint: str, access_id: str, access_secret: str) -> None:
        self._api = TuyaOpenAPI(endpoint, access_id, access_secret)
        self._endpoint = endpoint
        self._access_id = access_id
        self._access_secret = access_secret

    def connect(self) -> None:
        self._api.connect()

    def reconnect(self) -> bool:
        """พยายามเชื่อมต่อ Tuya Cloud ใหม่เมื่อเน็ตหลุดหรือ token หมดอายุ"""
        try:
            print("Attempting to reconnect to Tuya Cloud...")
            self._api = TuyaOpenAPI(self._endpoint, self._access_id, self._access_secret)
            self._api.connect()
            print("Tuya reconnected successfully!")
            return True
        except Exception as error:
            print(f"Tuya reconnect failed: {error}")
            return False

    def read_device(self, device_id: str) -> DeviceSnapshot | None:
        """Return the device's connectivity and, only when online, its reading.

        None means the state is unknown (API error); callers skip that device.
        An offline device never yields values: the cloud returns stale cached data.
        """
        info = self._get(f"/v1.0/iot-03/devices/{device_id}", device_id)
        if info is None:
            return None

        result = info.get("result") or {}
        online = result.get("online")
        if not isinstance(online, bool):
            print(f"Online status missing in device info [{device_id}]:", result)
            return None
        if not online:
            return DeviceSnapshot(online=False, reading=None)

        # The device info may already carry the data points; otherwise ask /status.
        reading = self._parse_reading(result.get("status"), device_id, quiet=True)
        if reading is None:
            reading = self.read_sensor(device_id)
        if reading is None:
            return None
        return DeviceSnapshot(online=True, reading=reading)

    def read_sensor(self, device_id: str) -> Reading | None:
        """Return (temperature °C, humidity %) from /status, or None on any failure."""
        response = self._get(f"/v1.0/iot-03/devices/{device_id}/status", device_id)
        if response is None:
            return None
        return self._parse_reading(response.get("result"), device_id)

    # ── internals ─────────────────────────────────────────────────────────
    def _get(self, path: str, device_id: str) -> dict | None:
        """GET with automatic reconnect on token invalid or network error."""
        response = self._api.get(path, {})

        if not response or not response.get("success"):
            print(f"Tuya API Error [{device_id}]:", response)

            # Token หมดอายุ หรือเน็ตหลุด → พยายาม reconnect 1 ครั้ง
            should_reconnect = (
                response is None
                or response.get("code") == TOKEN_INVALID_CODE
                or not response.get("success")
            )
            if should_reconnect:
                if self.reconnect():
                    response = self._api.get(path, {})
                    if response and response.get("success"):
                        return response

            print(f"Unable to read device [{device_id}].")
            return None
        return response

    @staticmethod
    def _parse_reading(items, device_id: str, quiet: bool = False) -> Reading | None:
        values = {
            item.get("code"): item.get("value")
            for item in (items or [])
            if isinstance(item, dict)
        }
        temp = values.get("va_temperature")
        hum = values.get("va_humidity")

        if temp is None or hum is None:
            if not quiet:
                print(f"Sensor data is incomplete [{device_id}]:", values)
            return None

        try:
            return Reading(float(temp) / 10.0, float(hum) / 10.0)
        except (TypeError, ValueError) as error:
            print(f"Invalid sensor values [{device_id}]:", error)
            return None