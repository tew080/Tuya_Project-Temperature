"""Acknowledgements ("รับทราบ") of alarm episodes. Shared by the Telegram listener
thread and the main loop, so everything is behind a lock."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime

from .config import AckConfig
from .models import Device, Reading


@dataclass(frozen=True)
class Ack:
    episode: str
    user_id: str
    name: str
    position: str
    ts: datetime
    device: Device
    reading: Reading | None
    title: str

    @property
    def detail(self) -> str:  # text written to the Events sheet
        return f"{self.title} | รับทราบโดย {self.name} | ตำแหน่ง: {self.position}"


class AckStore:
    def __init__(self, cfg: AckConfig) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._by_episode: dict[str, list[Ack]] = {}
        self._last_ack: dict[str, float] = {}   # episode -> monotonic time of last press
        self._to_log: list[Ack] = []

    def wants_button(self, episode: str | None, phase: str) -> bool:
        return self.cfg.enabled and bool(episode) and phase in ("start", "ongoing")

    def add(self, ack: Ack) -> bool:
        """True = first press by this person. A repeat press only extends the quiet time."""
        with self._lock:
            self._last_ack[ack.episode] = time.monotonic()
            acks = self._by_episode.setdefault(ack.episode, [])
            if any(a.user_id == ack.user_id for a in acks):
                return False
            acks.append(ack)
            self._to_log.append(ack)
            return True

    def acks(self, episode: str | None) -> list[Ack]:
        with self._lock:
            return list(self._by_episode.get(episode or "", []))

    def suppressed(self, episode: str | None) -> bool:
        """True while repeats of this episode should stay silent."""
        if not (self.cfg.enabled and self.cfg.suppress_repeat and episode):
            return False
        with self._lock:
            last = self._last_ack.get(episode)
        return last is not None and time.monotonic() - last < self.cfg.resume_after

    def clear(self, episode: str | None) -> None:
        """Call when the episode ends (recovery)."""
        with self._lock:
            self._by_episode.pop(episode or "", None)
            self._last_ack.pop(episode or "", None)

    def drain(self) -> list[Ack]:
        """Acks not yet written to the data log (called from the main loop)."""
        with self._lock:
            items, self._to_log = self._to_log, []
        return items
