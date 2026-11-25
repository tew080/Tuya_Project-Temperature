"""Telegram Bot API: message builder, sender, the guide buttons and acknowledgements.

Alerts for outages and temperature problems carry an inline keyboard:
  [✅ รับทราบเหตุการณ์]                    -> records who acknowledged (ACK_ENABLED=1)
  [📋 ข้อควรปฏิบัติเบื้องต้น]              -> opens guide page in Telegram
  [⚡ ข้อควรปฏิบัติกรณีไฟฟ้าดับ]            -> swaps the keyboard to:
        [ไฟฟ้าดับไม่เกิน 1 ชั่วโมง]          -> opens guide page
        [ไฟฟ้าดับเกิน 1 ชั่วโมง]             -> opens guide page
        [⬅ กลับ]
  [🧊 ข้อควรปฏิบัติกรณีตู้เย็นเก็บวัคซีนเสีย] -> opens guide page

Guide buttons are URL buttons (Telegram opens them in its in-app browser).
The power-outage submenu and the acknowledgement use callback buttons.
After an acknowledgement the names are listed under the message and, with ACK_PIN=1,
the episode's first message is pinned until the episode ends.
The Google Sheet link (SHEET_URL) is a clickable text line inside the message.
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path

import requests

from .ack_store import Ack, AckStore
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
CB_ACK = "ack"                  # constant: the episode is looked up from the message id
ACK_BUTTON = "✅ รับทราบเหตุการณ์"
MAX_TRACKED_MESSAGES = 200      # messages whose buttons stay usable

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


@dataclass(frozen=True)
class _MsgCtx:
    """What the listener thread needs to know about a sent alert message."""
    episode: str | None
    device: Device
    reading: Reading | None
    title: str
    text: str          # message body without the acknowledgement list
    guides: bool       # message carries the guide buttons
    ack: bool          # message carries the acknowledgement button


def guide_needed(episode: str | None, phase: str) -> bool:
    """Buttons only for outage / temperature alarms, never for recovery or reports."""
    return phase != "end" and bool(episode) and episode.endswith(GUIDE_EPISODE_SUFFIXES)


def _url_button(text: str, urls: dict[str, str], key: str) -> dict | None:
    url = urls.get(key)
    return {"text": text, "url": url} if url else None


def _ack_button(show: bool) -> dict | None:
    return {"text": ACK_BUTTON, "callback_data": CB_ACK} if show else None


def _keyboard(*rows: list[dict | None]) -> dict:
    """Drop buttons whose page is not ready, and drop empty rows."""
    kept = [[b for b in row if b is not None] for row in rows]
    return {"inline_keyboard": [row for row in kept if row]}


def main_keyboard(urls: dict[str, str], ack: bool = False, guides: bool = True) -> dict:
    rows: list[list[dict | None]] = [[_ack_button(ack)]]
    if guides:
        rows += [
            [_url_button("📋 ข้อควรปฏิบัติเบื้องต้น", urls, "basic")],
            [{"text": "⚡ ข้อควรปฏิบัติกรณีไฟฟ้าดับ", "callback_data": CB_POWER}],
            [_url_button("🧊 ข้อควรปฏิบัติกรณีตู้เย็นเก็บวัคซีนเสีย", urls, "fridge")],
        ]
    return _keyboard(*rows)


def power_keyboard(urls: dict[str, str], ack: bool = False) -> dict:
    return _keyboard(
        [_ack_button(ack)],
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
    sheet_url: str | None = None,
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
        #f"Device ID: <code>{_esc(device.id)}</code>",
        "",
        f"🌡 <b>{_esc(temperature_text)}</b>",
        f"Humidity: <b>{_esc(humidity_text)}</b>",
        f"Connection: {connection_emoji} <b>{'ONLINE' if online else 'OFFLINE'}</b>",
        SEPARATOR,
        _esc(detail),
        f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</i>",
        *([f'📊 <a href="{escape(sheet_url, quote=True)}">เปิดชีตบันทึกข้อมูล</a>']
          if sheet_url else []),
        SEPARATOR,
        "",
        f"<i>{_esc(FOOTER_TEXT)}</i>",
    ]
    return "\n".join(lines)[:MAX_MESSAGE_LENGTH]


class TelegramNotifier:
    def __init__(
        self,
        token: str,
        chat_id: str,
        thread_id: int | None = None,
        acks: AckStore | None = None,
        sheet_url: str | None = None,
        sheet_all: bool = False,
    ) -> None:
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
        # acknowledgements (shared between the main loop and the listener thread)
        self._acks = acks
        self._sheet_url = sheet_url      # clickable link to the Google Sheet (optional)
        self._sheet_all = sheet_all      # True: also on reports / recovery messages
        self._ctx: OrderedDict[int, _MsgCtx] = OrderedDict()   # message_id -> context
        self._ctx_lock = threading.Lock()
        self._pinned: dict[str, int] = {}         # episode -> pinned message_id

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

    # ── message context (for acknowledgements) ────────────────────────────

    def _remember(self, message_id: int, ctx: _MsgCtx) -> None:
        with self._ctx_lock:
            self._ctx[message_id] = ctx
            while len(self._ctx) > MAX_TRACKED_MESSAGES:
                self._ctx.popitem(last=False)

    def _recall(self, message_id: int | None) -> _MsgCtx | None:
        if message_id is None:
            return None
        with self._ctx_lock:
            return self._ctx.get(message_id)

    def _forget_episode(self, episode: str) -> None:
        """After recovery the old buttons expire: a late press must not touch a new alarm."""
        with self._ctx_lock:
            for message_id in [m for m, c in self._ctx.items() if c.episode == episode]:
                del self._ctx[message_id]

    def _ack_block(self, episode: str | None) -> str:
        acks = self._acks.acks(episode) if self._acks else []
        if not acks:
            return ""
        lines = [SEPARATOR, "✅ <b>รับทราบเหตุการณ์แล้ว</b>"]
        for number, ack in enumerate(acks, 1):
            lines.append(
                f"{number}. {_esc(ack.name)} — {_esc(ack.position)} "
                f"<i>({ack.ts:%H:%M})</i>"
            )
        return "\n" + "\n".join(lines)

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
        reply to it, and "end" forgets it (and unpins it).
        """
        ack_on = self._acks is not None and self._acks.wants_button(episode, phase)
        guides_on = guide_needed(episode, phase)
        link = self._sheet_url if (guides_on or ack_on or self._sheet_all) else None
        text = build_message(device, title, color, reading, detail, online, link)

        payload: dict = {
            "chat_id": self._chat_id,
            "text": (text + (self._ack_block(episode) if ack_on else ""))[:MAX_MESSAGE_LENGTH],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if self._thread_id is not None:
            payload["message_thread_id"] = self._thread_id

        if guides_on or ack_on:
            if guides_on:
                self._refresh_guides()
            payload["reply_markup"] = main_keyboard(self._guides.urls, ack_on, guides_on)

        anchor = None
        if episode and phase in ("ongoing", "end"):
            anchor = self._anchors.get(episode)
        if anchor is not None:
            payload["reply_to_message_id"] = anchor
            payload["allow_sending_without_reply"] = True

        accepted, message_id = self._post(payload, f"{device.name} | {title}")
        if accepted and message_id is not None and (guides_on or ack_on):
            self._remember(
                message_id,
                _MsgCtx(episode, device, reading, title, text, guides_on, ack_on),
            )
        if accepted and episode:
            if phase == "start" and message_id is not None:
                self._anchors[episode] = message_id
            elif phase == "end":
                self._anchors.pop(episode, None)
                self._forget_episode(episode)
                if self._acks is not None:
                    self._acks.clear(episode)
                    if self._acks.cfg.unpin_on_end:
                        self._unpin_episode(episode)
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

    # ── pinning ───────────────────────────────────────────────────────────

    def _pin_episode(self, episode: str, pressed_id: int | None) -> None:
        """Pin the episode's first message (listener thread, after an acknowledgement)."""
        target = self._anchors.get(episode) or pressed_id
        if target is None:
            return
        with self._ctx_lock:
            if episode in self._pinned:      # already pinned
                return
            self._pinned[episode] = target
        body = self._api("pinChatMessage", {
            "chat_id": self._chat_id,
            "message_id": target,
            "disable_notification": True,
        })
        if body is None:                     # failed: the next press may try again
            with self._ctx_lock:
                self._pinned.pop(episode, None)
            print("Pin failed: the bot must be an admin with the 'Pin messages' right")
        else:
            print(f"Pinned message {target} for {episode}")

    def _unpin_episode(self, episode: str) -> None:
        """Unpin when the episode ends (main loop: uses the main session)."""
        with self._ctx_lock:
            target = self._pinned.pop(episode, None)
        if target is None:
            return
        try:
            response = self._session.post(
                f"{TELEGRAM_API}/bot{self._token}/unpinChatMessage",
                json={"chat_id": self._chat_id, "message_id": target},
                timeout=REQUEST_TIMEOUT,
            )
            if response.status_code != 200:
                print("Unpin failed:", response.status_code, self._redact(response.text[:200]))
            else:
                print(f"Unpinned message {target} for {episode}")
        except requests.RequestException as error:
            print("Unpin error:", self._redact(error))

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

        data = query.get("data") or ""
        message_id = message.get("message_id")

        if data == CB_ACK:
            self._handle_ack(query, query_id, message_id)
            return

        # Stop the loading spinner first, so the button responds immediately.
        self._answer_callback(query_id)
        ctx = self._recall(message_id)
        ack = bool(ctx and ctx.ack)
        if data == CB_POWER:
            self._set_keyboard(message_id, power_keyboard(self._guides.urls, ack))
        elif data == CB_BACK:
            self._set_keyboard(message_id, main_keyboard(self._guides.urls, ack))

    def _handle_ack(self, query: dict, query_id: str, message_id: int | None) -> None:
        ctx = self._recall(message_id)
        if self._acks is None or ctx is None or not ctx.ack or not ctx.episode:
            # unknown message: restart happened, episode ended, or too old
            self._answer_callback(query_id, "ปุ่มนี้หมดอายุแล้ว")
            return
        episode = ctx.episode

        user = query.get("from") or {}
        user_id = str(user.get("id", ""))
        name = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p)
        name = name or str(user.get("username") or user_id)
        if user.get("username"):
            name += f" (@{user['username']})"

        position = self._acks.cfg.staff.get(user_id)
        if position is None:
            print(f"Ack from unregistered user: {name} id={user_id} (add to TELEGRAM_STAFF)")
            position = "ไม่ระบุตำแหน่ง"

        is_new = self._acks.add(Ack(
            episode=episode, user_id=user_id, name=name, position=position,
            ts=datetime.now(), device=ctx.device, reading=ctx.reading, title=ctx.title,
        ))
        self._answer_callback(
            query_id, "บันทึกการรับทราบแล้ว" if is_new else "คุณรับทราบเหตุการณ์นี้แล้ว"
        )

        if is_new:
            print(f"Acknowledged: {ctx.device.name} | {ctx.title} | {name} | {position}")
            self._api("editMessageText", {
                "chat_id": self._chat_id,
                "message_id": message_id,
                "text": (ctx.text + self._ack_block(episode))[:MAX_MESSAGE_LENGTH],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": main_keyboard(self._guides.urls, True, ctx.guides),
            })

        # Outside the `is_new` block: a repeat press retries a pin that failed earlier.
        if self._acks.cfg.pin:
            self._pin_episode(episode, message_id)

    def _answer_callback(self, query_id: str, text: str | None = None) -> None:
        payload = {"callback_query_id": query_id}
        if text:
            payload["text"] = text
        self._api("answerCallbackQuery", payload)

    def _set_keyboard(self, message_id: int | None, keyboard: dict) -> None:
        """Swap the buttons under an alert (open or close the power-outage options)."""
        if message_id is None:
            return
        self._api("editMessageReplyMarkup", {
            "chat_id": self._chat_id,
            "message_id": message_id,
            "reply_markup": keyboard,
        })