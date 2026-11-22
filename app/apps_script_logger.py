"""Google Sheets logging through a Google Apps Script Web App (no service account)."""
from __future__ import annotations

import json
from typing import Sequence

import requests

from .data_logger import EVENTS, READINGS, BufferedLogger
from .models import Device

REQUEST_TIMEOUT = (10, 30)  # (connect, read): cold starts take seconds, a dead network must fail fast
SHEET_BY_KIND = {READINGS: "Readings", EVENTS: "Events"}


class AppsScriptLogger(BufferedLogger):
    NAME = "Apps Script logging"

    def __init__(
        self, url: str, token: str, devices: Sequence[Device], log_interval: int,
        limits: dict | None = None,
    ) -> None:
        super().__init__(devices, log_interval)
        self._url = url
        self._token = token
        self._limits = limits
        self._session = requests.Session()

    def _post(self, payload: dict) -> dict:
        body = json.dumps({**payload, "token": self._token})
        try:
            # Apps Script answers POST with a 302 to the result; requests follows it.
            response = self._session.post(
                self._url,
                data=body.encode("utf-8"),
                headers={"Content-Type": "text/plain; charset=utf-8"},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as error:
            # Keep the deployment URL out of logs.
            raise RuntimeError(str(error).replace(self._url, "<apps-script-url>")) from None

        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RuntimeError(
                "Response is not JSON. Redeploy the Web App with "
                "'Execute as: Me' and 'Who has access: Anyone'."
            ) from None
        if not data.get("ok"):
            raise RuntimeError(f"Apps Script error: {data.get('error')}")
        return data

    def _connect(self) -> None:
        payload = {
            "action": "setup",
            "devices": [{"id": d.id, "name": d.name} for d in self._devices],
        }
        if self._limits:
            payload["limits"] = self._limits
        data = self._post(payload)
        print(f"Apps Script connected: {data.get('spreadsheet', 'spreadsheet')}")

    def _send(self, kind: str, records: list[dict], batch_id: str) -> None:
        def stamp(record: dict) -> str:  # ISO-8601 with UTC offset, parsed by the script
            return record["ts"].astimezone().isoformat(timespec="seconds")

        if kind == READINGS:
            rows = [
                [stamp(r), r["location"], r["device_id"],
                 r["temperature"], r["humidity"], r["status"]]
                for r in records
            ]
        else:
            rows = [
                [stamp(r), r["location"], r["device_id"], r["event"],
                 r["temperature"], r["humidity"], r["detail"]]
                for r in records
            ]
        self._post({
            "action": "append",
            "sheet": SHEET_BY_KIND[kind],
            "batch_id": batch_id,
            "rows": rows,
        })
