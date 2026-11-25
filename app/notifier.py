"""Notification channel interface and fan-out over several channels."""
from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING, Protocol, Sequence

from .models import Device, Reading

if TYPE_CHECKING:
    from .ack_store import AckStore

RETRY_MAX_AGE = 30 * 60   # seconds: a missed message older than this is dropped
RETRY_MAX_QUEUE = 20      # missed messages kept per channel
RETRY_BACKOFF = 60        # seconds between retry attempts for a channel that is still down


class Notifier(Protocol):
    def send_flex(
        self,
        device: Device,
        title: str,
        color: str,
        reading: Reading | None,
        detail: str,
        online: bool = True,
        precautions: bool = True,
        episode: str | None = None,
        phase: str = "single",
    ) -> bool:
        """Deliver one alert/report. Return True only when the channel accepted it."""


class MultiNotifier:
    """Send every message to all configured channels.

    Returns True when at least one channel accepted it, so the alert latches in
    alerts.py advance. Requiring all channels would make a working channel re-send
    the same alert every cycle while another one is down.

    A channel that missed a message while another one delivered it keeps that message
    in a small queue and re-sends it (prefixed "[DELAYED]") from retry_pending(),
    which the main loop calls every cycle. If ALL channels fail nothing is queued:
    alerts.py retries the event itself on the next cycle.
    """

    def __init__(self, notifiers: Sequence[Notifier], ack_store: "AckStore | None" = None) -> None:
        if not notifiers:
            raise ValueError("At least one notification channel is required")
        self._acks = ack_store  # when set, acknowledged episodes stay quiet (ACK_SUPPRESS_REPEAT)
        self._notifiers = tuple(notifiers)
        self._pending: list[deque] = [deque(maxlen=RETRY_MAX_QUEUE) for _ in self._notifiers]
        self._next_retry = [0.0] * len(self._notifiers)

    def send_flex(
        self,
        device: Device,
        title: str,
        color: str,
        reading: Reading | None,
        detail: str,
        online: bool = True,
        precautions: bool = True,
        episode: str | None = None,
        phase: str = "single",
    ) -> bool:
        if phase == "ongoing" and self._acks is not None and self._acks.suppressed(episode):
            print(f"Repeat suppressed (acknowledged): {device.name} | {title}")
            return True  # counts as delivered: alerts.py restarts its repeat timer
        kwargs = dict(
            device=device, title=title, color=color, reading=reading, detail=detail,
            online=online, precautions=precautions, episode=episode, phase=phase,
        )
        # Deliberately not short-circuiting: every channel must get the message.
        results = [notifier.send_flex(**kwargs) for notifier in self._notifiers]
        if any(results) and not all(results):
            for index, ok in enumerate(results):
                if not ok:
                    self._pending[index].append((time.monotonic(), kwargs))
        return any(results)

    def retry_pending(self) -> None:
        """Re-send messages that a channel missed while another one delivered them."""
        now = time.monotonic()
        for index, (notifier, queue) in enumerate(zip(self._notifiers, self._pending)):
            name = type(notifier).__name__
            if not queue or now < self._next_retry[index]:
                continue
            while queue:
                queued_at, kwargs = queue[0]
                if now - queued_at > RETRY_MAX_AGE:
                    queue.popleft()
                    print(f"{name}: delayed message dropped (too old): {kwargs['title']}")
                    continue
                delayed = {**kwargs, "title": "[DELAYED] " + kwargs["title"]}
                if notifier.send_flex(**delayed):
                    queue.popleft()
                else:
                    self._next_retry[index] = now + RETRY_BACKOFF
                    break  # channel still down: back off, then try again