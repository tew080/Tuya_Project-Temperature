"""Guide pages hosted on Telegraph (telegra.ph).

Telegram opens these links in its in-app browser when a button is pressed.
Pages are created once and edited only when the content in this file changes
(detected by a hash). The Telegraph access token is kept in data/telegraph.json.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import requests

TELEGRAPH_API = "https://api.telegra.ph"
TIMEOUT = 15
AUTHOR = "T307 Monitor"
SOP_NOTE = "ปฏิบัติตามแนวทางและ SOP ของโรงพยาบาลเป็นหลัก"


def _p(text: str) -> dict:
    return {"tag": "p", "children": [text]}


def _h(text: str) -> dict:
    return {"tag": "h4", "children": [text]}


def _ol(items: list[str]) -> dict:
    return {"tag": "ol", "children": [{"tag": "li", "children": [i]} for i in items]}


def _ul(items: list[str]) -> dict:
    return {"tag": "ul", "children": [{"tag": "li", "children": [i]} for i in items]}


def _note() -> dict:
    return {"tag": "blockquote", "children": [SOP_NOTE]}


# Content must be reviewed by the hospital's drug/vaccine responsible person.
GUIDE_PAGES: dict[str, dict] = {
    "basic": {
        "title": "ข้อควรปฏิบัติเบื้องต้น",
        "nodes": [
            _h("ขั้นตอนปฏิบัติ"),
            _ol([
                "แจ้งผู้รับผิดชอบ หัวหน้าเวร และหัวหน้าฝ่าย ตามลำดับ",
                "ตรวจสอบและปรับอุณหภูมิให้อยู่ในช่วงที่กำหนด",
                "แจ้งเจ้าหน้าที่ทันทีเมื่อพบค่าผิดปกติต่อเนื่อง",
                "บันทึกเหตุการณ์และดำเนินการตามขั้นตอนที่กำหนด",
            ]),
            _note(),
        ],
    },
    "power_short": {
        "title": "ข้อควรปฏิบัติ: ไฟฟ้าดับไม่เกิน 1 ชั่วโมง",
        "nodes": [
            _h("ขั้นตอนปฏิบัติ"),
            _ul([
                "ย้ายไอซ์แพ็กจากช่องแช่แข็งลงมาไว้ชั้นล่างของตู้เย็น",
                "ปิดประตูตู้เย็นไว้ ห้ามเปิดเด็ดขาด",
            ]),
            _note(),
        ],
    },
    "power_long": {
        "title": "ข้อควรปฏิบัติ: ไฟฟ้าดับเกิน 1 ชั่วโมง",
        "nodes": [
            _h("ขั้นตอนปฏิบัติ"),
            _ul([
                "ย้ายวัคซีนและยาทั้งหมดไปเก็บในตู้เย็นห้องให้คำปรึกษา "
                "หรือกระติกน้ำแข็ง/ลังโฟม ที่อุณหภูมิ 2–8 องศาเซลเซียส",
            ]),
            _note(),
        ],
    },
    "fridge": {
        "title": "ข้อควรปฏิบัติ: ตู้เย็นเก็บวัคซีนเสีย",
        "nodes": [
            _h("ขั้นตอนปฏิบัติ"),
            _ol([
                "ย้ายวัคซีนและยาทั้งหมดไปเก็บในตู้เย็นห้องให้คำปรึกษา "
                "หรือกระติกน้ำแข็ง/ลังโฟม ที่อุณหภูมิ 2–8 องศาเซลเซียส",
                "แจ้งซ่อม หรือจัดหาตู้เย็นใหม่",
            ]),
            _note(),
        ],
    },
}


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _call(method: str, params: dict) -> dict:
    response = requests.post(f"{TELEGRAPH_API}/{method}", data=params, timeout=TIMEOUT)
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegraph {method}: {body.get('error')}")
    return body["result"]


class GuidePages:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self.urls: dict[str, str] = {}   # page key -> public URL (replaced atomically)

    def ensure(self) -> bool:
        """Create or update every guide page. Return True when all pages have a URL."""
        store = _load(self._path)
        urls: dict[str, str] = {}
        try:
            if not store.get("access_token"):
                account = _call("createAccount", {"short_name": AUTHOR, "author_name": AUTHOR})
                store["access_token"] = account["access_token"]
            token = store["access_token"]
            pages = store.setdefault("pages", {})

            for key, guide in GUIDE_PAGES.items():
                content = json.dumps(guide["nodes"], ensure_ascii=False)
                digest = hashlib.sha256((guide["title"] + content).encode("utf-8")).hexdigest()
                entry = pages.get(key)
                if entry and entry.get("hash") == digest:
                    urls[key] = entry["url"]
                    continue

                params = {
                    "access_token": token,
                    "title": guide["title"],
                    "content": content,
                    "author_name": AUTHOR,
                    "return_content": "false",
                }
                result = None
                if entry:
                    try:
                        result = _call("editPage", {**params, "path": entry["path"]})
                    except RuntimeError:
                        result = None  # page was deleted or unknown: create it again
                if result is None:
                    result = _call("createPage", params)

                pages[key] = {"path": result["path"], "url": result["url"], "hash": digest}
                urls[key] = result["url"]
        except (RuntimeError, requests.RequestException, KeyError, ValueError) as error:
            print("Guide pages (Telegraph) not ready, will retry:", error)
        finally:
            _save(self._path, store)
            self.urls = urls

        complete = len(urls) == len(GUIDE_PAGES)
        if complete:
            print("Guide pages ready (Telegraph)")
        return complete