"""Telegram Bot API: message builder (same content as the LINE Flex Message) and sender."""
from __future__ import annotations

import time
from datetime import datetime
from html import escape

import requests

from .line_notifier import (
    BRAND_HEADER,
    FOOTER_TEXT,
    PRECAUTION_LINES,
    PRECAUTIONS_TITLE,
)
from .models import Device, Reading

TELEGRAM_API = "https://api.telegram.org"
REQUEST_TIMEOUT = 15
MAX_MESSAGE_LENGTH = 4096       # Telegram sendMessage text limit
MAX_DETAIL_LENGTH = 2000        # keeps the whole message far below the limit
MAX_RETRY_AFTER = 10            # seconds; longer flood waits are left to the next cycle

# Telegram has no per-message colors: the LINE header color becomes a status emoji.
COLOR_EMOJI = {
    "#175CD3": "🔵",  # temperature too low
    "#B42318": "🔴",  # temperature too high / offline
    "#D92D20": "🔴",  # report: temperature out of range
    "#B54708": "🟠",  # humidity too high
    "#D97706": "🟠",  # report: humidity out of range
    "#027A48": "🟢",  # recovered / OK / online
    "#475467": "⚫",
}
DEFAULT_EMOJI = "⚪"
SEPARATOR = "──────────────"


def _esc(value: object) -> str:
    return escape(str(value), quote=False)


def _precaution_lines(enabled: bool) -> list[str]:
    """Precautions block (title, lines, spacer); empty when disabled (recovery/status)."""
    if not enabled:
        return []
    return [
        f"<b>{_esc(PRECAUTIONS_TITLE)}</b>",
        *(_esc(line) for line in PRECAUTION_LINES),
        "",
    ]


def build_message(
    device: Device,
    title: str,
    color: str,
    reading: Reading | None,
    detail: str,
    online: bool = True,
    precautions: bool = True,
) -> str:
    """HTML text with the same fields and order as the LINE Flex Message.
    reading is None for an offline device: values are shown as '--'."""
    temperature_text = f"{reading.temperature:.1f} °C" if reading else "-- °C"
    humidity_text = f"{reading.humidity:.1f} %" if reading else "-- %"
    status_emoji = COLOR_EMOJI.get(color.upper(), DEFAULT_EMOJI)
    connection_emoji = "🟢" if online else "🔴"
    if len(detail) > MAX_DETAIL_LENGTH:
        detail = detail[: MAX_DETAIL_LENGTH - 1] + "…"

    lines = [
        f"{status_emoji} <b>{_esc(title)}</b>",
        SEPARATOR,
        f"<b>{_esc(BRAND_HEADER)}</b>",
        f"📍 <b>Location: {_esc(device.name)}</b>",
        f"Device ID: <code>{_esc(device.id)}</code>",
        "",
        f"🌡 <b>{_esc(temperature_text)}</b>",
        f"Humidity: <b>{_esc(humidity_text)}</b>",
        f"Connection: {connection_emoji} <b>{'ONLINE' if online else 'OFFLINE'}</b>",
        SEPARATOR,
        _esc(detail),
        f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</i>",
        SEPARATOR,
        *_precaution_lines(precautions),
        f"<i>{_esc(FOOTER_TEXT)}</i>",
    ]
    return "\n".join(lines)[:MAX_MESSAGE_LENGTH]


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, thread_id: int | None = None) -> None:
        self._token = token
        self._chat_id = chat_id
        self._thread_id = thread_id
        self._url = f"{TELEGRAM_API}/bot{token}/sendMessage"
        self._session = requests.Session()
        self._anchors: dict[str, int] = {}  # alarm episode -> message_id of its start message
        self._failing = False  # True while sends are failing (for the recovery notice)

    def _redact(self, text: object) -> str:
        """Request errors embed the URL, which contains the bot token."""
        return str(text).replace(self._token, "<token>")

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
        """Send one message. Return True only when Telegram accepts it.

        phase "start" remembers the message for `episode`; "ongoing" and "end"
        reply to it, and "end" forgets it. Without a remembered message the
        text is sent as a plain message (e.g. after a restart).
        """
        payload: dict = {
            "chat_id": self._chat_id,
            "text": build_message(device, title, color, reading, detail, online, precautions),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if self._thread_id is not None:
            payload["message_thread_id"] = self._thread_id

        anchor = None
        if episode and phase in ("ongoing", "end"):
            anchor = self._anchors.get(episode)
        if anchor is not None:
            payload["reply_to_message_id"] = anchor
            # Still send if the original message was deleted.
            payload["allow_sending_without_reply"] = True

        accepted, message_id = self._post(payload, f"{device.name} | {title}")
        if accepted and episode:
            if phase == "start" and message_id is not None:
                self._anchors[episode] = message_id
            elif phase == "end":
                self._anchors.pop(episode, None)
        return accepted

    def _post(self, payload: dict, label: str) -> tuple[bool, int | None]:
        """Return (accepted, message_id). message_id is None when unknown or rejected."""
        for attempt in range(2):
            try:
                response = self._session.post(self._url, json=payload, timeout=REQUEST_TIMEOUT)
            except requests.RequestException as error:
                self._failing = True
                print(f"Telegram Connection Error [{label}]:", self._redact(error))
                return False, None

            try:
                body = response.json()
            except ValueError:
                body = {}

            if response.status_code == 200 and body.get("ok") is True:
                if self._failing:
                    self._failing = False
                    print("Telegram channel recovered: messages are being delivered again")
                print(f"Telegram notification sent: {label}")
                message_id = (body.get("result") or {}).get("message_id")
                return True, message_id if isinstance(message_id, int) else None

            retry_after = (body.get("parameters") or {}).get("retry_after")
            if (
                response.status_code == 429
                and attempt == 0
                and isinstance(retry_after, (int, float))
                and 0 < retry_after <= MAX_RETRY_AFTER
            ):
                time.sleep(retry_after)
                continue

            self._failing = True
            print(
                f"Telegram Error [{label}]:",
                response.status_code,
                self._redact(response.text[:300]),
            )
            return False, None
        return False, None