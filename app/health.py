"""External heartbeat (dead-man's switch), e.g. healthchecks.io / Uptime Kuma push URL.

If the whole monitor stops (PC off, crash, hang, no internet) the pings stop and the
external service raises the alarm: something the monitor cannot do for itself.
"""
from __future__ import annotations

import time

import requests

TIMEOUT = 10


class Heartbeat:
    def __init__(self, url: str | None, interval: int) -> None:
        self._url = url
        self._interval = interval
        self._last = float("-inf")
        self._failing = False

    def ping(self) -> None:
        """Call once per healthy cycle; it self-throttles to `interval` seconds."""
        if not self._url or time.monotonic() - self._last < self._interval:
            return
        self._last = time.monotonic()  # also on failure: no hammering while offline
        try:
            response = requests.get(self._url, timeout=TIMEOUT)
            ok = response.status_code < 400
            error: object = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            ok, error = False, str(exc).replace(self._url, "<heartbeat-url>")
        if ok:
            if self._failing:
                self._failing = False
                print("Heartbeat recovered")
        else:
            self._failing = True
            print("Heartbeat failed:", error)
