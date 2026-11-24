"""Telegram Bot API: message builder, sender, and the guide buttons.

Alerts for outages and temperature problems carry an inline keyboard:
  [📋 ข้อควรปฏิบัติเบื้องต้น]              -> opens guide page in Telegram
  [⚡ ข้อควรปฏิบัติกรณีไฟฟ้าดับ]            -> swaps the keyboard to:
        [ไฟฟ้าดับไม่เกิน 1 ชั่วโมง]          -> opens guide page
        [ไฟฟ้าดับเกิน 1 ชั่วโมง]             -> opens guide page
        [⬅ กลับ]
  [🧊 ข้อควรปฏิบัติกรณีตู้เย็นเก็บวัคซีนเสีย] -> opens guide page

Guide buttons are URL buttons (Telegram opens them in its in-app browser).
Only the power-outage submenu uses callback buttons, which swap the keyboard.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from html import escape
from pathlib import Path

import requests

from .guide_pages import GUIDE_PAGES, GuidePages
from .line_notifier import BRAND_HEADER, FOOTER_TEXT
from .models import Device, Reading

TELEGRAM_API = "https://api.telegram.org"
REQUEST_TIMEOUT = 15
MAX_MESSAGE_LENGTH = 4096       # Telegram sendMessage text limit
MAX_DETAIL_LENGTH = 2000
MAX_RETRY_AFTER = 10            # seconds; longer flood waits are left to the next cycle
LONG_POLL_SECONDS = 25          # getUpdates waits up to this long for a button press
POLL_BACKOFF = 5                # seconds to wait after a polling error
GUIDE_RETRY_INTERVAL = 60       # seconds between attempts to (re)create guide pages
GUIDE_STORE = Path(__file__).resolve().parent.parent / "data" / "telegraph.json"

CB_POWER = "g:power"
CB_BACK = "g:back"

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
# Episodes that get the guide keyboard: outage / offline sensor / temperature problems.
GUIDE_EPISODE_SUFFIXES = (":offline", ":temp_low", ":temp_high")


def guide_needed(episode: str | None, phase: str) -> bool:
    """Buttons only for outage / temperature alarms, never for recovery or reports."""
    return phase != "end" and bool(episode) and episode.endswith(GUIDE_EPISODE_SUFFIXES)


def _url_button(text: str, urls: dict[str, str], key: str) -> dict | None:
    url = urls.get(key)
    return {"text": text, "url": url} if url else None


def _keyboard(*rows: list[dict | None]) -> dict:
    """Drop buttons whose page is not ready, and drop empty rows."""
    kept = [[b for b in row if b is not None] for row in rows]
    return {"inline_keyboard": [row for row in kept if row]}


def main_keyboard(urls: dict[str, str]) -> dict:
    return _keyboard(
        [_url_button("📋 ข้อควรปฏิบัติเบื้องต้น", urls, "basic")],
        [{"text": "⚡ ข้อควรปฏิบัติกรณีไฟฟ้าดับ", "callback_data": CB_POWER}],
        [_url_button("🧊 ข้อควรปฏิบัติกรณีตู้เย็นเก็บวัคซีนเสีย", urls, "fridge")],
    )


def power_keyboard(urls: dict[str, str]) -> dict:
    return _keyboard(
        [_url_button("ไฟฟ้าดับไม่เกิน 1 ชั่วโมง", urls, "power_short")],
        [_url_button("ไฟฟ้าดับเกิน 1 ชั่วโมง", urls, "power_long")],
        [{"text": "⬅ กลับ", "callback_data": CB_BACK}],
    )


def _esc(value: object) -> str:
    return escape(str(value), quote=False)


def build_message(
    device: Device,
    title: str,
    color: str,
    reading: Reading | None,
    detail: str,
    online: bool = True,
) -> str:
    """HTML text with the same fields and order as the LINE Flex Message.
    Precautions are not part of the body; they are behind the guide buttons."""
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
        f"<i>{_esc(FOOTER_TEXT)}</i>",
    ]
    return "\n".join(lines)[:MAX_MESSAGE_LENGTH]


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, thread_id: int | None = None) -> None:
        self._token = token
        self._chat_id = chat_id
        self._thread_id = thread_id
        self._url = f"{TELEGRAM_API}/bot{token}/sendMessage"
        self._session = requests.Session()        # used by the main loop only
        self._poll_session = requests.Session()   # used by the listener thread only
        self._anchors: dict[str, int] = {}        # alarm episode -> start message_id
        self._failing = False
        self._update_offset = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._guides = GuidePages(GUIDE_STORE)
        self._last_guide_try = float("-inf")

    # ── lifecycle ─────────────────────────────────────────────────────────

    def start(self) -> None:
        """Create guide pages and start the button listener. Call once after setup."""
        if self._thread is not None:
            return
        self._refresh_guides(force=True)
        self._thread = threading.Thread(
            target=self._poll_loop, name="telegram-callbacks", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ── guide pages ───────────────────────────────────────────────────────

    def _refresh_guides(self, force: bool = False) -> None:
        """Create or update guide pages. Rate limited so a Telegraph outage
        does not slow down the monitor cycle."""
        if len(self._guides.urls) == len(GUIDE_PAGES):
            return
        now = time.monotonic()
        if not force and now - self._last_guide_try < GUIDE_RETRY_INTERVAL:
            return
        self._last_guide_try = now
        self._guides.ensure()

    # ── sending ───────────────────────────────────────────────────────────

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
        precautions: bool = True,  # accepted for the notifier interface; not shown here
        episode: str | None = None,
        phase: str = "single",
    ) -> bool:
        """Send one message. Return True only when Telegram accepts it.

        phase "start" remembers the message for `episode`; "ongoing" and "end"
        reply to it, and "end" forgets it.
        """
        payload: dict = {
            "chat_id": self._chat_id,
            "text": build_message(device, title, color, reading, detail, online),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if self._thread_id is not None:
            payload["message_thread_id"] = self._thread_id

        if guide_needed(episode, phase):
            self._refresh_guides()
            payload["reply_markup"] = main_keyboard(self._guides.urls)

        anchor = None
        if episode and phase in ("ongoing", "end"):
            anchor = self._anchors.get(episode)
        if anchor is not None:
            payload["reply_to_message_id"] = anchor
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

    def _api(self, method: str, payload: dict) -> dict | None:
        """Call a Bot API method from the listener thread. Returns the body or None."""
        try:
            response = self._poll_session.post(
                f"{TELEGRAM_API}/bot{self._token}/{method}",
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )
            body = response.json()
        except (requests.RequestException, ValueError) as error:
            print(f"Telegram {method} error:", self._redact(error))
            return None
        if response.status_code != 200 or body.get("ok") is not True:
            print(f"Telegram {method} error:", response.status_code,
                  self._redact(response.text[:200]))
            return None
        return body

    # ── button handling (background thread) ───────────────────────────────

    def _poll_loop(self) -> None:
        """Long-poll for button presses. Runs independently of the monitor cycle,
        so a press is answered within seconds instead of waiting for the next cycle."""
        url = f"{TELEGRAM_API}/bot{self._token}/getUpdates"
        while not self._stop.is_set():
            try:
                response = self._poll_session.get(
                    url,
                    params={
                        "offset": self._update_offset,
                        "timeout": LONG_POLL_SECONDS,
                        "allowed_updates": json.dumps(["callback_query"]),
                    },
                    timeout=LONG_POLL_SECONDS + 10,
                )
                body = response.json()
                if response.status_code != 200 or body.get("ok") is not True:
                    raise RuntimeError(
                        f"HTTP {response.status_code}: {self._redact(response.text[:200])}"
                    )
            except (requests.RequestException, ValueError, RuntimeError) as error:
                print("Telegram poll error (retry soon):", self._redact(error))
                self._stop.wait(POLL_BACKOFF)
                continue

            for update in body.get("result") or []:
                self._update_offset = update["update_id"] + 1
                try:
                    self._handle_update(update)
                except Exception as error:  # one bad update must not stop the listener
                    print("Telegram update error:", self._redact(error))

    def _handle_update(self, update: dict) -> None:
        query = update.get("callback_query") or {}
        query_id = query.get("id")
        if not query_id:
            return

        message = query.get("message") or {}
        # Only accept presses from the configured chat.
        if str((message.get("chat") or {}).get("id", "")) != str(self._chat_id):
            self._answer_callback(query_id)
            return

        # Stop the loading spinner first, so the button responds immediately.
        self._answer_callback(query_id)

        data = query.get("data")
        alert_id = message.get("message_id")
        if data == CB_POWER:
            self._set_keyboard(alert_id, power_keyboard(self._guides.urls))
        elif data == CB_BACK:
            self._set_keyboard(alert_id, main_keyboard(self._guides.urls))

    def _answer_callback(self, query_id: str) -> None:
        self._api("answerCallbackQuery", {"callback_query_id": query_id})

    def _set_keyboard(self, message_id: int | None, keyboard: dict) -> None:
        """Swap the buttons under an alert (open or close the power-outage options)."""
        if message_id is None:
            return
        self._api("editMessageReplyMarkup", {
            "chat_id": self._chat_id,
            "message_id": message_id,
            "reply_markup": keyboard,
        })