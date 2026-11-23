"""Persist alarm latches across restarts so a restart never loses the real start time
of an ongoing alarm or re-announces it as a brand-new one."""
from __future__ import annotations

import json
import os
from dataclasses import fields
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .models import DeviceState

PERSISTED_BOOLS = ("temp_low_alert", "temp_high_alert", "hum_alert")
PERSISTED_TRISTATE = ("online",)  # True / False / None
PERSISTED_DATETIMES = (
    "temp_low_since", "temp_high_since", "hum_since", "offline_since", "offline_alert_since",
    "last_report_slot",
)
MAX_AGE_HOURS = 72  # ignore a stale state file (monitor was off for days)


class StateStore:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._last_dump = ""

    def load(self, device_ids: Iterable[str]) -> dict[str, DeviceState]:
        ids = list(device_ids)  # may be a generator: it is needed more than once
        states = {device_id: DeviceState() for device_id in ids}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            saved_at = datetime.fromisoformat(raw["saved_at"])
            if (datetime.now() - saved_at).total_seconds() > MAX_AGE_HOURS * 3600:
                print("Saved alarm state is older than 72 h: ignored")
                return states
            for device_id, data in (raw.get("devices") or {}).items():
                state = states.get(device_id)
                if state is None:
                    continue
                for key in PERSISTED_BOOLS:
                    setattr(state, key, bool(data.get(key, False)))
                for key in PERSISTED_TRISTATE:
                    value = data.get(key)
                    setattr(state, key, value if isinstance(value, bool) else None)
                for key in PERSISTED_DATETIMES:
                    value = data.get(key)
                    setattr(state, key, datetime.fromisoformat(value) if value else None)
            restored = sum(
                1 for s in states.values()
                if s.temp_low_alert or s.temp_high_alert or s.hum_alert
            )
            if restored:
                print(f"Alarm state restored after restart: {restored} device(s) in alarm")
        except FileNotFoundError:
            pass
        except Exception as error:  # corrupt file must never stop the monitor
            print(f"Could not read saved state (starting clean): {error!r}")
            return {device_id: DeviceState() for device_id in ids}
        return states

    def save(self, states: dict[str, DeviceState]) -> None:
        devices = {}
        for device_id, state in states.items():
            entry: dict = {}
            for key in PERSISTED_BOOLS + PERSISTED_TRISTATE:
                entry[key] = getattr(state, key)
            for key in PERSISTED_DATETIMES:
                value = getattr(state, key)
                entry[key] = value.isoformat(timespec="seconds") if value else None
            devices[device_id] = entry
        dump = json.dumps(devices, sort_keys=True)
        if dump == self._last_dump:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"saved_at": datetime.now().isoformat(timespec="seconds"),
                            "devices": devices}, indent=1),
                encoding="utf-8",
            )
            os.replace(tmp, self._path)  # atomic: never leaves a half-written file
            self._last_dump = dump
        except OSError as error:
            print(f"Could not save state: {error!r}")