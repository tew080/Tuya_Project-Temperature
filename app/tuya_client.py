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
        """Reconnect to Tuya Cloud after a network drop or token expiry.

        [FIX] สร้าง TuyaOpenAPI ใหม่ใน local variable ก่อน; swap self._api เฉพาะเมื่อ
        connect() สำเร็จ ป้องกันกรณีที่ connect() ล้มเหลวแล้ว self._api กลายเป็น
        object ที่ใช้ไม่ได้ ทำให้ทุก read หลังจากนั้น fail เงียบๆ ทั้งหมด
        """
        try:
            print("Attempting to reconnect to Tuya Cloud...")
            new_api = TuyaOpenAPI(self._endpoint, self._access_id, self._access_secret)
            new_api.connect()
            self._api = new_api  # swap หลังจาก connect สำเร็จเท่านั้น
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
        """GET from the Tuya API, with one automatic reconnect + retry on
        network failure or token expiry.

        [FIX] เงื่อนไข reconnect แคบลง: reconnect เฉพาะเมื่อ response เป็น None
        (network fail) หรือ code == 1010 (token หมดอายุ) เท่านั้น
        กรณีอื่น เช่น permission denied (1106), device ID ผิด, rate limit
        ไม่ reconnect เพราะการ reconnect ไม่ช่วยและสร้าง connection churn
        """
        response = self._api.get(path, {})

        if not response or not response.get("success"):
            print(f"Tuya API Error [{device_id}]:", response)

            should_reconnect = (
                response is None                           # network / connection lost
                or response.get("code") == TOKEN_INVALID_CODE  # token expired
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