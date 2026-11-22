"""Notification channel interface and fan-out over several channels."""
from __future__ import annotations

from typing import Protocol, Sequence

from .models import Device, Reading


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
    """

    def __init__(self, notifiers: Sequence[Notifier]) -> None:
        if not notifiers:
            raise ValueError("At least one notification channel is required")
        self._notifiers = tuple(notifiers)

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
        # Deliberately not short-circuiting: every channel must get the message.
        results = [
            notifier.send_flex(
                device, title, color, reading, detail, online, precautions,
                episode=episode, phase=phase,
            )
            for notifier in self._notifiers
        ]
        return any(results)