"""Telegram Bot API: message builder, sender, the guide buttons and acknowledgements.

Alerts for outages and temperature problems carry an inline keyboard:
  [✅ รับทราบเหตุการณ์]                    -> records who acknowledged (ACK_ENABLED=1)
  [📋 ข้อควรปฏิบัติ / บันทึกการดำเนินการ]  -> swaps the keyboard to the list of guides
        (basic / power outage up to 1 h / power outage over 1 h / vaccine fridge broken):
        STEP_ENABLED=1: picking one posts a checklist message (reply to the alert) with one
          "ดำเนินการแล้ว" button per step and a link to the guide page. A press shows who
          did it and logs a STEP_DONE event (Google Sheet "Ack").
        STEP_ENABLED=0: every entry is a URL button that opens the guide page.
        [⬅ กลับ]
  [✅ รับทราบผลดำเนินการ]                  -> under the guide button (STEP_ENABLED=1);
                                              logs an ACTION_ACKNOWLEDGED event

The list of guides, the checklist and the acknowledgement use callback buttons.
After an acknowledgement the names are listed under the message and, with ACK_PIN=1,
the episode's first message is pinned until the episode ends.
The Google Sheet link (SHEET_URL) is a clickable text line inside the message,
with the SOP link (SOP_URL) under it.
Alarms older than BOARD_AFTER are collected in ONE pinned summary message, which is
edited every cycle and posted again every BOARD_REPEAT. Their separate [ONGOING]
reminders stop on Telegram. When an alarm ends, its [ONGOING] messages are deleted;
when no long alarm is left, the summary is unpinned and deleted.

Reply anchors and pins of running alarms are cached in data/telegram_cache.json, so
a restart does not break the start -> ongoing -> recovered reply thread.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path

import requests

from .ack_store import Ack, AckStore, ActionAck, StepDone
from .board import Alarm
from .guide_pages import GUIDE_PAGES, GUIDE_STEPS, GuidePages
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
CACHE_FILE = Path(__file__).resolve().parent.parent / "data" / "telegram_cache.json"
CACHE_MAX_AGE = 72 * 3600       # seconds; same limit as the saved alarm state (state_store.py)

CB_MENU = "g:menu"              # open the list of guides
CB_BACK = "g:back"
CB_ACK = "ack"                  # constant: the episode is looked up from the message id
CB_STEP_OPEN = "s:t:"           # + guide key        -> post the checklist of that guide
CB_STEP_DONE = "s:d:"           # + guide key + ":" + step number -> mark the step done
CB_ACTION_ACK = "aack"          # "รับทราบผลดำเนินการ" on an alert (episode from the message id)
ACTION_TOPIC = "alert"          # AckStore key: one list per episode, not per guide
GUIDES_BUTTON = "📋 ข้อควรปฏิบัติ / บันทึกการดำเนินการ"
ACK_BUTTON = "✅ รับทราบเหตุการณ์"
ACTION_ACK_BUTTON = "✅ รับทราบผลดำเนินการ"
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
BOARD_FILE = Path(__file__).resolve().parent.parent / "data" / "telegram_board.json"
BOARD_LABELS = {
    "temp_low": ("🔵", "อุณหภูมิต่ำ"),
    "temp_high": ("🔴", "อุณหภูมิสูง"),
    "hum": ("🟠", "ความชื้นสูง"),
    "offline": ("⚫", "ออฟไลน์"),
    "read": ("⚫", "อ่านค่าไม่ได้"),
}
RESOLVED_TEXT = "✅ กลับมาปกติแล้ว"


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
    steps: bool = False  # guide list opens checklists (STEP_ENABLED) instead of page links


@dataclass(frozen=True)
class _StepCtx:
    """A checklist message: which episode and which guide it belongs to."""
    episode: str
    key: str
    device: Device
    reading: Reading | None
    title: str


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


def main_keyboard(ack: bool = False, guides: bool = True, action: bool = False) -> dict:
    return _keyboard(
        [_ack_button(ack)],
        [{"text": GUIDES_BUTTON, "callback_data": CB_MENU} if guides else None],
        [{"text": ACTION_ACK_BUTTON, "callback_data": CB_ACTION_ACK} if action else None],
    )


def guides_keyboard(urls: dict[str, str], steps: bool) -> dict:
    """The list of guides: a checklist button each (steps) or a link to the page."""
    rows: list[list[dict | None]] = []
    for key in GUIDE_STEPS:
        title = GUIDE_PAGES[key]["title"]
        if steps:
            rows.append([{"text": title, "callback_data": CB_STEP_OPEN + key}])
        else:
            rows.append([_url_button(title, urls, key)])
    rows.append([{"text": "⬅ กลับ", "callback_data": CB_BACK}])
    return _keyboard(*rows)


def checklist_keyboard(key: str, done: set[int] | dict[int, object]) -> dict:
    """One button per step."""
    rows = []
    for number in range(1, len(GUIDE_STEPS[key]) + 1):
        label = (f"✅ ข้อ {number} — บันทึกแล้ว" if number in done
                 else f"☐ ข้อ {number} — ดำเนินการแล้ว")
        rows.append([{"text": label, "callback_data": f"{CB_STEP_DONE}{key}:{number}"}])
    return {"inline_keyboard": rows}


def _esc(value: object) -> str:
    return escape(str(value), quote=False)


def _sop_line(url: str) -> str:
    return f'📄 <a href="{escape(url, quote=True)}">เปิด SOP</a>'


def build_message(
    device: Device,
    title: str,
    color: str,
    reading: Reading | None,
    detail: str,
    online: bool = True,
    sheet_url: str | None = None,
    sop_url: str | None = None,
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
        *([_sop_line(sop_url)] if sop_url else []),
        SEPARATOR,
        "",
        f"<i>{_esc(FOOTER_TEXT)}</i>",
    ]
    return "\n".join(lines)[:MAX_MESSAGE_LENGTH]


class _EpisodeCache:
    """Reply anchors (start message of an alarm) and pinned messages, per episode.

    Kept in a small JSON file so a restart during an alarm does not lose the reply thread
    (start -> [ONGOING] -> [RECOVERED]) or forget which message has to be unpinned.
    Used by the main loop and the listener thread, so everything is behind a lock.
    Entries older than CACHE_MAX_AGE, or written for another chat, are ignored.
    A broken file never stops the monitor: the cache just starts empty.
    """

    def __init__(self, path: Path, chat_id: str) -> None:
        self._path = Path(path)
        self._chat_id = str(chat_id)
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, dict]] = {"anchors": {}, "pinned": {}}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if str(raw.get("chat_id")) != self._chat_id:
                return
            now = time.time()
            for kind in self._data:
                for episode, entry in (raw.get(kind) or {}).items():
                    if (
                        isinstance(entry, dict)
                        and isinstance(entry.get("id"), int)
                        and now - float(entry.get("at", 0)) <= CACHE_MAX_AGE
                    ):
                        self._data[kind][episode] = {"id": entry["id"], "at": float(entry["at"])}
            anchors, pinned = len(self._data["anchors"]), len(self._data["pinned"])
            if anchors or pinned:
                print(f"Telegram cache restored: {anchors} reply thread(s), {pinned} pinned")
        except FileNotFoundError:
            pass
        except Exception as error:  # corrupt file must never stop the monitor
            print(f"Could not read Telegram cache (starting empty): {error!r}")
            self._data = {"anchors": {}, "pinned": {}}

    def _save(self) -> None:  # caller holds the lock
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"chat_id": self._chat_id, **self._data}, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            os.replace(tmp, self._path)  # atomic: never leaves a half-written file
        except OSError as error:
            print(f"Could not save Telegram cache: {error!r}")

    def _put(self, kind: str, episode: str, message_id: int) -> None:  # caller holds the lock
        now = time.time()
        for table in self._data.values():  # drop expired entries of episodes that never ended
            for key in [k for k, e in table.items() if now - e["at"] > CACHE_MAX_AGE]:
                del table[key]
        self._data[kind][episode] = {"id": message_id, "at": now}
        self._save()

    def _pop(self, kind: str, episode: str) -> int | None:  # caller holds the lock
        entry = self._data[kind].pop(episode, None)
        if entry is not None:
            self._save()
        return entry["id"] if entry else None

    # reply anchors
    def anchor(self, episode: str) -> int | None:
        with self._lock:
            entry = self._data["anchors"].get(episode)
            return entry["id"] if entry else None

    def set_anchor(self, episode: str, message_id: int) -> None:
        with self._lock:
            self._put("anchors", episode, message_id)

    def drop_anchor(self, episode: str) -> None:
        with self._lock:
            self._pop("anchors", episode)

    # pinned messages
    def claim_pin(self, episode: str, message_id: int) -> bool:
        """True = the caller may pin now; False = this episode is already pinned."""
        with self._lock:
            if episode in self._data["pinned"]:
                return False
            self._put("pinned", episode, message_id)
            return True

    def release_pin(self, episode: str) -> int | None:
        """Forget a pin (failed pin call, or episode ended). Returns the message that was pinned."""
        with self._lock:
            return self._pop("pinned", episode)


class _BoardStore:
    """Message ids that must be removed later: the summary and the [ONGOING] reminders.
    Saved to a file so a restart does not leave them behind. Main loop only."""

    def __init__(self, path: Path, chat_id: str) -> None:
        self._path = Path(path)
        self._chat_id = str(chat_id)
        self.board: dict | None = None            # {"id", "at", "text"}
        self.repeats: dict[str, list[int]] = {}   # episode -> [ONGOING] message ids
        self.trash: list[int] = []                # to remove; retried until Telegram answers
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if str(raw.get("chat_id")) == self._chat_id:
                self.board = raw.get("board")
                self.repeats = dict(raw.get("repeats") or {})
                self.trash = list(raw.get("trash") or [])
        except FileNotFoundError:
            pass
        except Exception as error:  # corrupt file must never stop the monitor
            print(f"Could not read Telegram summary file (starting empty): {error!r}")

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "chat_id": self._chat_id, "board": self.board,
                "repeats": self.repeats, "trash": self.trash,
            }, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as error:
            print(f"Could not save Telegram summary file: {error!r}")


class TelegramNotifier:
    def __init__(
        self,
        token: str,
        chat_id: str,
        thread_id: int | None = None,
        acks: AckStore | None = None,
        sheet_url: str | None = None,
        sheet_all: bool = False,
        sop_url: str | None = None,
    ) -> None:
        self._token = token
        self._chat_id = chat_id
        self._thread_id = thread_id
        self._url = f"{TELEGRAM_API}/bot{token}/sendMessage"
        self._session = requests.Session()        # used by the main loop only
        self._poll_session = requests.Session()   # used by the listener thread only
        self._cache = _EpisodeCache(CACHE_FILE, str(chat_id))   # episode -> start / pinned message_id
        self._failing = False
        self._update_offset = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._guides = GuidePages(GUIDE_STORE)
        self._last_guide_try = float("-inf")
        # acknowledgements (shared between the main loop and the listener thread)
        self._acks = acks
        self._sheet_url = sheet_url      # clickable link to the Google Sheet (optional)
        self._sop_url = sop_url          # clickable link to the SOP (optional)
        self._sheet_all = sheet_all      # True: also on reports / recovery messages
        self._ctx: OrderedDict[int, _MsgCtx] = OrderedDict()   # message_id -> context
        self._ctx_lock = threading.Lock()
        self._step_ctx: OrderedDict[int, _StepCtx] = OrderedDict()   # checklist message_id -> context
        # pinned summary (main loop only)
        self._board = _BoardStore(BOARD_FILE, str(chat_id))
        self._boarded: set[str] = set()          # episodes shown in the summary now
        self._latest_alert: dict[str, int] = {}  # episode -> newest message with live buttons
        self._first_alert: dict[str, int] = {}  # episode -> first alarm message of this run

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
        """Both acknowledgement lists shown under an alert."""
        if not self._acks:
            return ""
        lines: list[str] = []
        for heading, acks in (
            ("รับทราบเหตุการณ์แล้ว", self._acks.acks(episode)),
            ("รับทราบผลดำเนินการแล้ว", self._acks.action_acks(episode, ACTION_TOPIC)),
        ):
            if not acks:
                continue
            lines += [SEPARATOR, f"✅ <b>{heading}</b>"]
            for number, ack in enumerate(acks, 1):
                lines.append(
                    f"{number}. {_esc(ack.name)} — {_esc(ack.position)} "
                    f"<i>({ack.ts:%H:%M})</i>"
                )
        return "".join("\n" + line for line in lines)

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
        if phase == "ongoing" and episode in self._boarded:
            return True  # the pinned summary reminds for this alarm
        ack_on = self._acks is not None and self._acks.wants_button(episode, phase)
        guides_on = guide_needed(episode, phase)
        steps_on = guides_on and self._acks is not None and self._acks.cfg.steps
        link = self._sheet_url if (guides_on or ack_on or self._sheet_all) else None
        # SOP link: same messages as the sheet link
        sop = self._sop_url if (guides_on or ack_on or self._sheet_all) else None
        text = build_message(device, title, color, reading, detail, online, link, sop)

        payload: dict = {
            "chat_id": self._chat_id,
            "text": (text + (self._ack_block(episode) if ack_on or steps_on else ""))[:MAX_MESSAGE_LENGTH],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if self._thread_id is not None:
            payload["message_thread_id"] = self._thread_id

        if guides_on or ack_on:
            if guides_on:
                self._refresh_guides()
            payload["reply_markup"] = main_keyboard(ack_on, guides_on, steps_on)

        anchor = None
        if episode and phase in ("ongoing", "end"):
            anchor = self._cache.anchor(episode)
        if anchor is not None:
            payload["reply_to_message_id"] = anchor
            payload["allow_sending_without_reply"] = True

        accepted, message_id = self._post(payload, f"{device.name} | {title}")
        if accepted and message_id is not None and (guides_on or ack_on):
            self._remember(
                message_id,
                _MsgCtx(episode, device, reading, title, text, guides_on, ack_on, steps_on),
            )
            self._latest_alert[episode] = message_id
            if phase == "start":
                self._first_alert[episode] = message_id
        if accepted and message_id is not None and episode and phase == "ongoing":
            self._board.repeats.setdefault(episode, []).append(message_id)
            self._board.save()
        if accepted and episode:
            if phase == "start" and message_id is not None:
                self._cache.set_anchor(episode, message_id)
            elif phase == "end":
                self._cache.drop_anchor(episode)
                self._close_checklists(episode)
                self._finalize_first_message(episode)  # before the lists are cleared
                self._remove_repeats(episode)
                self._forget_episode(episode)
                pinned = self._cache.release_pin(episode)   # always forget: the next alarm may pin again
                if self._acks is not None:
                    self._acks.clear(episode)
                    if self._acks.cfg.unpin_on_end and pinned is not None:
                        self._unpin_message(pinned, episode)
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
        target = self._cache.anchor(episode) or pressed_id
        if target is None or not self._cache.claim_pin(episode, target):
            return                           # nothing to pin, or already pinned
        body = self._api("pinChatMessage", {
            "chat_id": self._chat_id,
            "message_id": target,
            "disable_notification": True,
        })
        if body is None:                     # failed: the next press may try again
            self._cache.release_pin(episode)
            print("Pin failed: the bot must be an admin with the 'Pin messages' right")
        else:
            print(f"Pinned message {target} for {episode}")

    def _unpin_message(self, target: int, episode: str) -> None:
        """Unpin when the episode ends (main loop: uses the main session)."""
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

    # ── pinned summary of long-running alarms (main loop) ─────────────────

    def _main_api(self, method: str, payload: dict) -> tuple[bool | None, dict]:
        """(True, body) accepted | (False, body) refused | (None, {}) try again later."""
        try:
            response = self._session.post(
                f"{TELEGRAM_API}/bot{self._token}/{method}",
                json=payload, timeout=REQUEST_TIMEOUT,
            )
            body = response.json()
        except (requests.RequestException, ValueError) as error:
            print(f"Telegram {method} error:", self._redact(error))
            return None, {}
        if response.status_code == 200 and body.get("ok") is True:
            return True, body
        description = str(body.get("description", ""))
        if "message is not modified" in description:
            return True, body
        print(f"Telegram {method} error:", response.status_code, self._redact(description))
        if response.status_code == 429 or response.status_code >= 500:
            return None, body
        return False, body

    def _remove_message(self, message_id: int) -> bool:
        """Delete a message. If Telegram refuses (older than 48 h), replace its text and
        drop the buttons. False = network trouble, try again later."""
        target = {"chat_id": self._chat_id, "message_id": message_id}
        ok, body = self._main_api("deleteMessage", target)
        if ok is False and "not found" not in str(body.get("description", "")):
            self._main_api("unpinChatMessage", target)
            ok, _ = self._main_api("editMessageText", {**target, "text": RESOLVED_TEXT})
        return ok is not None

    def _empty_trash(self) -> None:
        if not self._board.trash:
            return
        for message_id in list(self._board.trash):
            if not self._remove_message(message_id):
                break
            self._board.trash.remove(message_id)
        self._board.save()

    def _remove_repeats(self, episode: str) -> None:
        """Alarm ended: delete its [ONGOING] reminders."""
        self._boarded.discard(episode)
        self._latest_alert.pop(episode, None)
        self._board.trash += self._board.repeats.pop(episode, [])
        self._board.save()
        self._empty_trash()

    def _finalize_first_message(self, episode: str) -> None:
        """The first alarm message stays: write the complete acknowledgement lists on it,
        because presses made on a reminder are about to be deleted with that reminder."""
        anchor_id = self._first_alert.pop(episode, None)
        ctx = self._recall(anchor_id)
        block = self._ack_block(episode)
        if ctx is None or not block:
            return
        self._main_api("editMessageText", {
            "chat_id": self._chat_id,
            "message_id": anchor_id,
            "text": (ctx.text + block)[:MAX_MESSAGE_LENGTH],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        })

    def _message_link(self, message_id: int | None) -> str | None:
        chat = str(self._chat_id)
        if message_id is None or not chat.startswith("-100"):
            return None  # only supergroups / channels have message links
        return f"https://t.me/c/{chat[4:]}/{message_id}"

    def _board_text(self, alarms: list[Alarm], now: datetime) -> str:
        minutes = self._acks.cfg.board_after // 60
        lines = [f"📌 <b>เหตุการณ์ค้างเกิน {minutes} นาที ({len(alarms)} รายการ)</b>", SEPARATOR]
        for alarm in sorted(alarms, key=lambda a: a.since):
            emoji, label = BOARD_LABELS[alarm.kind]
            value = ""
            if alarm.reading is not None:
                value = (f" {alarm.reading.humidity:.1f} %" if alarm.kind == "hum"
                         else f" {alarm.reading.temperature:.1f} °C")
            hours, mins = divmod(int((now - alarm.since).total_seconds() // 60), 60)
            duration = f"{hours} ชม. {mins} นาที" if hours else f"{mins} นาที"
            lines.append(f"{emoji} <b>{_esc(alarm.device.name)}</b> — {label}{value}")
            detail = f"     นาน {duration} (ตั้งแต่ {alarm.since:%H:%M})"
            if self._acks.cfg.enabled:
                detail += " · " + (
                    "รับทราบแล้ว" if self._acks.acks(alarm.episode) else "<b>ยังไม่รับทราบ</b>"
                )
            link = self._message_link(
                self._latest_alert.get(alarm.episode) or self._cache.anchor(alarm.episode)
            )
            if link:
                detail += f' · <a href="{link}">เปิดข้อความ</a>'
            lines.append(detail)
        lines.append(SEPARATOR)
        if self._sheet_url:
            lines.append(f'📊 <a href="{escape(self._sheet_url, quote=True)}">เปิดชีตบันทึกข้อมูล</a>')
        if self._sop_url:
            lines.append(_sop_line(self._sop_url))
        lines.append(f"<i>อัปเดต {now:%H:%M}</i>")
        return "\n".join(lines)[:MAX_MESSAGE_LENGTH]

    def update_board(self, alarms: list[Alarm]) -> None:
        """Call once per cycle with every running alarm."""
        if self._acks is None:
            return
        self._empty_trash()
        cfg = self._acks.cfg
        now = datetime.now()
        long_running = [
            a for a in alarms
            if cfg.board_after and (now - a.since).total_seconds() >= cfg.board_after
        ]
        board = self._board.board
        if not long_running:
            self._boarded = set()
            if board and self._remove_message(board["id"]):
                self._board.board = None
                self._board.save()
                print("Summary removed: no long-running alarm left")
            return

        text = self._board_text(long_running, now)
        episodes = {a.episode for a in long_running}
        # Post again for the notification sound, unless every alarm is in its quiet period.
        repost = board is None or (
            cfg.board_repeat > 0
            and time.time() - board["at"] >= cfg.board_repeat
            and not all(self._acks.suppressed(e) for e in episodes)
        )
        options = {"parse_mode": "HTML", "disable_web_page_preview": True}
        if not repost:
            if text != board.get("text"):
                ok, _ = self._main_api("editMessageText", {
                    "chat_id": self._chat_id, "message_id": board["id"], "text": text, **options,
                })
                if ok:
                    board["text"] = text
                elif ok is False:            # e.g. someone deleted it: post a new one next cycle
                    self._board.board = None
                self._board.save()
            self._boarded = episodes if self._board.board else set()
            return

        payload = {"chat_id": self._chat_id, "text": text, **options}
        if self._thread_id is not None:
            payload["message_thread_id"] = self._thread_id
        accepted, message_id = self._post(payload, "summary of long-running alarms")
        if not accepted or message_id is None:
            if board is None:
                self._boarded = set()        # no summary: keep the separate reminders
            return
        pinned, _ = self._main_api("pinChatMessage", {
            "chat_id": self._chat_id, "message_id": message_id, "disable_notification": True,
        })
        if not pinned:
            print("Pin failed: the bot must be an admin with the 'Pin messages' right")
        if board:
            self._board.trash.append(board["id"])
        self._board.board = {"id": message_id, "at": time.time(), "text": text}
        self._boarded = episodes
        self._board.save()
        self._empty_trash()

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
        if data == CB_ACTION_ACK:
            self._handle_action_ack(query, query_id, message_id)
            return
        if data.startswith(CB_STEP_DONE):
            self._handle_step_done(query, query_id, message_id, data)
            return
        if data.startswith(CB_STEP_OPEN):
            self._handle_step_open(query_id, message_id, data)
            return

        # Stop the loading spinner first, so the button responds immediately.
        self._answer_callback(query_id)
        ctx = self._recall(message_id)
        ack = bool(ctx and ctx.ack)
        if data == CB_MENU and ctx and ctx.guides:
            self._set_keyboard(message_id, guides_keyboard(self._guides.urls, ctx.steps))
        elif data == CB_BACK:
            self._set_keyboard(message_id, main_keyboard(ack, bool(ctx and ctx.guides), bool(ctx and ctx.steps)))

    def _handle_ack(self, query: dict, query_id: str, message_id: int | None) -> None:
        ctx = self._recall(message_id)
        if self._acks is None or ctx is None or not ctx.ack or not ctx.episode:
            # unknown message: restart happened, episode ended, or too old
            self._answer_callback(query_id, "ปุ่มนี้หมดอายุแล้ว")
            return
        episode = ctx.episode

        user_id, name, _ = self._who(query)
        # Fixed position for the event-ack button (ACK_POSITION); falls back to "ไม่ระบุตำแหน่ง"
        position = (self._acks.cfg.ack_position or "").strip() or "ไม่ระบุตำแหน่ง"

        is_new = self._acks.add(Ack(
            episode=episode, user_id=user_id, name=name, position=position,
            ts=datetime.now(), device=ctx.device, reading=ctx.reading, title=ctx.title,
        ))
        self._answer_callback(
            query_id, "บันทึกการรับทราบแล้ว" if is_new else "คุณรับทราบเหตุการณ์นี้แล้ว"
        )

        if is_new:
            print(f"Acknowledged: {ctx.device.name} | {ctx.title} | {name} | {position}")
            self._refresh_alert(message_id, ctx)

        # Outside the `is_new` block: a repeat press retries a pin that failed earlier.
        if self._acks.cfg.pin:
            self._pin_episode(episode, message_id)

    def _who(self, query: dict) -> tuple[str, str, str]:
        """(user id, display name, position) of the person who pressed a button."""
        user = query.get("from") or {}
        user_id = str(user.get("id", ""))
        name = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p)
        name = name or str(user.get("username") or user_id)   # account display name only, no @username

        position = self._acks.cfg.staff.get(user_id) if self._acks else None
        if position is None:
            print(f"Button press from unregistered user: {name} id={user_id} (add to TELEGRAM_STAFF)")
            position = "ไม่ระบุตำแหน่ง"
        return user_id, name, position

    # ── checklist ("ดำเนินการแล้ว" per guide step) ─────────────────────────

    def _checklist_text(self, sctx: _StepCtx) -> str:
        steps = GUIDE_STEPS[sctx.key]
        done = self._acks.steps(sctx.episode, sctx.key) if self._acks else {}
        lines = [
            f"📝 <b>{_esc(GUIDE_PAGES[sctx.key]['title'])}</b>",
            f"📍 {_esc(sctx.device.name)} · {_esc(sctx.title)}",
            SEPARATOR,
        ]
        for number, text in enumerate(steps, 1):
            who = done.get(number)
            if who is None:
                lines.append(f"{number}. ☐ {_esc(text)}")
            else:
                lines.append(
                    f"{number}. ✅ {_esc(text)}\n"
                    f"     <i>{_esc(who.name)} — {_esc(who.position)} ({who.ts:%H:%M})</i>"
                )
        lines.append(SEPARATOR)
        lines.append(
            "✅ <b>ดำเนินการครบทุกข้อแล้ว</b>" if len(done) == len(steps)
            else "<i>กดปุ่มด้านล่างเมื่อดำเนินการข้อนั้นแล้ว</i>"
        )
        url = self._guides.urls.get(sctx.key)
        if url:
            lines.append(f'📋 <a href="{escape(url, quote=True)}">เปิดหน้าข้อควรปฏิบัติ</a>')
        return "\n".join(lines)[:MAX_MESSAGE_LENGTH]

    def _refresh_alert(self, message_id: int | None, ctx: _MsgCtx) -> None:
        """Redraw an alert with the current acknowledgement lists."""
        self._api("editMessageText", {
            "chat_id": self._chat_id,
            "message_id": message_id,
            "text": (ctx.text + self._ack_block(ctx.episode))[:MAX_MESSAGE_LENGTH],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": main_keyboard(ctx.ack, ctx.guides, ctx.steps),
        })

    def _handle_action_ack(self, query: dict, query_id: str, message_id: int | None) -> None:
        """Record "รับทราบผลดำเนินการ" on an alert (fixed position from ACTION_ACK_POSITION)."""
        ctx = self._recall(message_id)
        if self._acks is None or ctx is None or not ctx.steps or not ctx.episode:
            self._answer_callback(query_id, "ปุ่มนี้หมดอายุแล้ว")
            return

        user_id, name, _ = self._who(query)
        position = (self._acks.cfg.action_ack_position or "").strip() or "ไม่ระบุตำแหน่ง"
        # Guides that have ticked steps go into the log's guide field.
        topics = ", ".join(
            GUIDE_PAGES[key]["title"] for key in GUIDE_STEPS
            if self._acks.steps(ctx.episode, key)
        ) or "ไม่มีข้อที่บันทึก"

        is_new = self._acks.add_action_ack(ActionAck(
            episode=ctx.episode, topic=ACTION_TOPIC, topic_title=topics,
            user_id=user_id, name=name, position=position,
            ts=datetime.now(), device=ctx.device, reading=ctx.reading, title=ctx.title,
        ))
        self._answer_callback(
            query_id,
            "บันทึกการรับทราบผลดำเนินการแล้ว" if is_new else "คุณรับทราบผลดำเนินการนี้แล้ว",
        )
        if is_new:
            print(f"Action acknowledged: {ctx.device.name} | {ctx.title} | {name} | {position}")
            self._refresh_alert(message_id, ctx)

    def _handle_step_open(self, query_id: str, message_id: int | None, data: str) -> None:
        """Post the checklist of one guide (once per episode and guide)."""
        key = data[len(CB_STEP_OPEN):]
        ctx = self._recall(message_id)
        if self._acks is None or ctx is None or not ctx.steps or not ctx.episode or key not in GUIDE_STEPS:
            self._answer_callback(query_id, "ปุ่มนี้หมดอายุแล้ว")
            return

        self._set_keyboard(  # close the guide list either way
            message_id, main_keyboard(ctx.ack, True, ctx.steps)
        )
        with self._ctx_lock:
            exists = any(
                s.episode == ctx.episode and s.key == key for s in self._step_ctx.values()
            )
        if exists:
            self._answer_callback(query_id, "มีรายการนี้อยู่แล้ว ดูข้อความตอบกลับใต้ข้อความแจ้งเตือน")
            return
        self._answer_callback(query_id)

        sctx = _StepCtx(ctx.episode, key, ctx.device, ctx.reading, ctx.title)
        payload: dict = {
            "chat_id": self._chat_id,
            "text": self._checklist_text(sctx),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": checklist_keyboard(key, {}),
            "reply_to_message_id": self._cache.anchor(ctx.episode) or message_id,
            "allow_sending_without_reply": True,
        }
        if self._thread_id is not None:
            payload["message_thread_id"] = self._thread_id
        body = self._api("sendMessage", payload)
        new_id = ((body or {}).get("result") or {}).get("message_id")
        if isinstance(new_id, int):
            with self._ctx_lock:
                self._step_ctx[new_id] = sctx
                while len(self._step_ctx) > MAX_TRACKED_MESSAGES:
                    self._step_ctx.popitem(last=False)

    def _handle_step_done(
        self, query: dict, query_id: str, message_id: int | None, data: str
    ) -> None:
        key, _, raw = data[len(CB_STEP_DONE):].rpartition(":")
        with self._ctx_lock:
            sctx = self._step_ctx.get(message_id) if message_id is not None else None
        steps = GUIDE_STEPS.get(key, [])
        if (
            self._acks is None or sctx is None or sctx.key != key
            or not raw.isdigit() or not 1 <= int(raw) <= len(steps)
        ):
            self._answer_callback(query_id, "ปุ่มนี้หมดอายุแล้ว")   # restart, episode ended, or too old
            return
        number = int(raw)

        user_id, name, position = self._who(query)
        is_new = self._acks.step_done(StepDone(
            episode=sctx.episode, topic=key, topic_title=GUIDE_PAGES[key]["title"],
            number=number, text=steps[number - 1], user_id=user_id, name=name,
            position=position, ts=datetime.now(), device=sctx.device,
            reading=sctx.reading, title=sctx.title,
        ))
        done = self._acks.steps(sctx.episode, key)
        if not is_new:
            who = done.get(number)
            self._answer_callback(
                query_id, f"ข้อ {number} ดำเนินการแล้วโดย {who.name}" if who else "บันทึกแล้ว"
            )
            return

        self._answer_callback(query_id, f"บันทึกข้อ {number} แล้ว")
        print(f"Step done: {sctx.device.name} | {key} #{number} | {name} | {position}")
        self._api("editMessageText", {
            "chat_id": self._chat_id,
            "message_id": message_id,
            "text": self._checklist_text(sctx),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": checklist_keyboard(key, done),
        })

    def _close_checklists(self, episode: str) -> None:
        """Episode ended (main loop): remove the buttons of its checklist messages."""
        with self._ctx_lock:
            ids = [m for m, s in self._step_ctx.items() if s.episode == episode]
            for message_id in ids:
                del self._step_ctx[message_id]
        for message_id in ids:
            try:
                self._session.post(
                    f"{TELEGRAM_API}/bot{self._token}/editMessageReplyMarkup",
                    json={
                        "chat_id": self._chat_id,
                        "message_id": message_id,
                        "reply_markup": {"inline_keyboard": []},
                    },
                    timeout=REQUEST_TIMEOUT,
                )
            except requests.RequestException as error:
                print("Close checklist error:", self._redact(error))

    def _answer_callback(self, query_id: str, text: str | None = None) -> None:
        payload = {"callback_query_id": query_id}
        if text:
            payload["text"] = text
        self._api("answerCallbackQuery", payload)

    def _set_keyboard(self, message_id: int | None, keyboard: dict) -> None:
        """Swap the buttons under an alert (open or close the list of guides)."""
        if message_id is None:
            return
        self._api("editMessageReplyMarkup", {
            "chat_id": self._chat_id,
            "message_id": message_id,
            "reply_markup": keyboard,
        })