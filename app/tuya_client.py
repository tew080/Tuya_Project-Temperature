"""Tuya Cloud access: connect, read online status and T307 temperature/humidity."""
from __future__ import annotations

import threading
import time

from tuya_connector import TuyaOpenAPI

from .models import DeviceSnapshot, Reading

TOKEN_INVALID_CODE = 1010
CALL_TIMEOUT = 30          # seconds; tuya_connector sets no timeout of its own
RECONNECT_COOLDOWN = 30    # seconds between automatic reconnect attempts
NETWORK_DOWN_HOLD = 15     # after a failed call, further calls fail fast for this long

# Physically plausible values for a T307 sensor; anything else is a glitch.
TEMP_VALID = (-40.0, 100.0)   # °C
HUM_VALID = (0.0, 100.0)      # %RH


def _run_with_timeout(fn, timeout: float, label: str):
    """Run a blocking library call in a daemon thread so a hung connection can never
    freeze the monitor. A call that hangs is abandoned (its thread ends on its own)."""
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except Exception as error:  # re-raised in the caller
            box["error"] = error

    thread = threading.Thread(target=target, daemon=True, name=f"tuya-{label}")
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise TimeoutError(f"Tuya {label} timed out after {timeout:.0f}s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _connect_ok(api, response) -> bool:
    """True only when a token was really obtained (connect() itself does not raise)."""
    if isinstance(response, dict):
        return response.get("success") is True
    token_info = getattr(api, "token_info", None)
    return bool(getattr(token_info, "access_token", None))


class TuyaClient:
    def __init__(self, endpoint: str, access_id: str, access_secret: str) -> None:
        self._api = TuyaOpenAPI(endpoint, access_id, access_secret)
        self._endpoint = endpoint
        self._access_id = access_id
        self._access_secret = access_secret
        self._last_reconnect = float("-inf")
        self._down_until = 0.0  # circuit breaker: monotonic time until calls fail fast

    def connect(self) -> bool:
        """Return True only when Tuya accepted the credentials."""
        try:
            response = _run_with_timeout(self._api.connect, CALL_TIMEOUT, "connect")
            if _connect_ok(self._api, response):
                return True
            print("Tuya connect failed:", response)
        except Exception as error:
            print(f"Tuya connect failed: {error!r}")
        return False

    def reconnect(self, force: bool = False) -> bool:
        """Reconnect to Tuya Cloud after a network drop or token expiry.

        A fresh TuyaOpenAPI is built first and swapped in only when connect() really
        succeeded, so a failed attempt never leaves self._api unusable.
        Automatic attempts are rate limited (RECONNECT_COOLDOWN) so a long outage with
        many devices does not turn into a storm of 30 s timeouts.
        """
        if not force and time.monotonic() - self._last_reconnect < RECONNECT_COOLDOWN:
            return False
        self._last_reconnect = time.monotonic()
        try:
            print("Attempting to reconnect to Tuya Cloud...")
            new_api = TuyaOpenAPI(self._endpoint, self._access_id, self._access_secret)
            response = _run_with_timeout(new_api.connect, CALL_TIMEOUT, "connect")
            if not _connect_ok(new_api, response):
                print("Tuya reconnect failed:", response)
                return False
            self._api = new_api
            self._down_until = 0.0
            print("Tuya reconnected successfully!")
            return True
        except Exception as error:
            print(f"Tuya reconnect failed: {error!r}")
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

    def _call(self, path: str):
        """One GET with a hard timeout. Any exception becomes None (= network failure).

        Circuit breaker: when the network is silently dropping packets every call would
        wait the full timeout (10 devices x 30 s). After one failure the following calls
        return None immediately, so a dead network costs one timeout per cycle, not ten.
        """
        if time.monotonic() < self._down_until:
            return None
        try:
            return _run_with_timeout(lambda: self._api.get(path, {}), CALL_TIMEOUT, "request")
        except Exception as error:
            print(f"Tuya request failed [{path}]: {error!r}")
            self._down_until = time.monotonic() + NETWORK_DOWN_HOLD
            return None

    def _get(self, path: str, device_id: str) -> dict | None:
        """GET from the Tuya API, with one automatic reconnect + retry on network
        failure, timeout or token expiry (code 1010). Other errors (permission,
        wrong device ID, rate limit, expired subscription) do not reconnect:
        it would not help and only causes connection churn.
        """
        response = self._call(path)

        if not response or not response.get("success"):
            print(f"Tuya API Error [{device_id}]:", response)

            should_reconnect = (
                response is None
                or response.get("code") == TOKEN_INVALID_CODE
            )
            if should_reconnect and self.reconnect():
                response = self._call(path)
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
            temperature, humidity = float(temp) / 10.0, float(hum) / 10.0
        except (TypeError, ValueError) as error:
            print(f"Invalid sensor values [{device_id}]:", error)
            return None

        if not (
            TEMP_VALID[0] <= temperature <= TEMP_VALID[1]
            and HUM_VALID[0] <= humidity <= HUM_VALID[1]
        ):
            print(
                f"Invalid sensor values [{device_id}]: out of physical range "
                f"({temperature:.1f} C, {humidity:.1f} %)"
            )
            return None
        return Reading(temperature, humidity)