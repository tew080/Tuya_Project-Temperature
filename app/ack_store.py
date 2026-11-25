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


@dataclass(frozen=True)
class StepDone:
    """One guide step ("ดำเนินการแล้ว" button) ticked by one person."""
    episode: str
    topic: str          # guide key: basic | power_short | power_long | fridge
    topic_title: str
    number: int         # 1-based position of the step in the guide
    text: str
    user_id: str
    name: str
    position: str
    ts: datetime
    device: Device
    reading: Reading | None
    title: str          # title of the alarm

    @property
    def detail(self) -> str:  # text written to the Events sheet (event "STEP_DONE")
        return (
            f"{self.title} | {self.topic_title} | ข้อ {self.number}: {self.text} | "
            f"ทำโดย {self.name} | ตำแหน่ง: {self.position}"
        )


class AckStore:
    def __init__(self, cfg: AckConfig) -> None:
        self.cfg = cfg
        self._lock = threading.Lock()
        self._by_episode: dict[str, list[Ack]] = {}
        self._last_ack: dict[str, float] = {}   # episode -> monotonic time of last press
        self._to_log: list[Ack] = []
        self._steps: dict[tuple[str, str], dict[int, StepDone]] = {}   # (episode, topic) -> step -> who
        self._steps_to_log: list[StepDone] = []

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
            for key in [k for k in self._steps if k[0] == (episode or "")]:
                del self._steps[key]

    def drain(self) -> list[Ack]:
        """Acks not yet written to the data log (called from the main loop)."""
        with self._lock:
            items, self._to_log = self._to_log, []
        return items

    # ── guide steps ("ดำเนินการแล้ว") ─────────────────────────────────────

    def step_done(self, done: StepDone) -> bool:
        """True = this step was ticked now. A step already ticked by someone stays as it is."""
        with self._lock:
            table = self._steps.setdefault((done.episode, done.topic), {})
            if done.number in table:
                return False
            table[done.number] = done
            self._steps_to_log.append(done)
            return True

    def steps(self, episode: str | None, topic: str) -> dict[int, StepDone]:
        with self._lock:
            return dict(self._steps.get((episode or "", topic), {}))

    def drain_steps(self) -> list[StepDone]:
        """Ticked steps not yet written to the data log (called from the main loop)."""
        with self._lock:
            items, self._steps_to_log = self._steps_to_log, []
        return items