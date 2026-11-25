"""LINE Messaging API: Flex Message builder and push sender."""
from __future__ import annotations

from datetime import datetime
from typing import Sequence

import requests

from .models import Device, Reading

LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"
REQUEST_TIMEOUT = 15


COLOR_ONLINE = "#027A48"
COLOR_OFFLINE = "#B42318"

# Message text shared with the Telegram notifier so both channels stay identical.
BRAND_HEADER = "T307 ENVIRONMENT MONITORING"
PRECAUTIONS_TITLE = "📋 ข้อควรปฏิบัติ"
PRECAUTION_LINES = (
    "• ตรวจสอบและปรับอุณหภูมิให้อยู่ในช่วงที่กำหนด",
    "• แจ้งเจ้าหน้าที่ทันทีหากพบค่าผิดปกติต่อเนื่อง",
    "• บันทึกเหตุการณ์และดำเนินการตามขั้นตอนที่กำหนด",
)
FOOTER_TEXT = "Tuya T307 Monitoring System"


def _precaution_items(enabled: bool) -> list[dict]:
    """Precautions section of the Flex Message; empty when disabled (recovery/status)."""
    if not enabled:
        return []
    return [
        {"type": "separator", "margin": "md"},
        {
            "type": "text",
            "text": PRECAUTIONS_TITLE,
            "size": "sm",
            "weight": "bold",
            "color": "#344054",
            "margin": "md",
        },
        {
            "type": "text",
            "text": "\n".join(PRECAUTION_LINES),
            "size": "xs",
            "color": "#667085",
            "wrap": True,
            "margin": "sm",
        },
    ]


def _sheet_link(url: str | None) -> list[dict]:
    """Clickable text line to the Google Sheet; empty when SHEET_URL is not set."""
    if not url:
        return []
    return [{
        "type": "text",
        "text": "📊 เปิดชีตบันทึกข้อมูล",
        "size": "sm",
        "color": "#0964e8",
        "decoration": "underline",
        "margin": "md",
        "action": {"type": "uri", "label": "เปิดชีต", "uri": url},
    }]


def build_flex_message(
    device: Device,
    title: str,
    color: str,
    reading: Reading | None,
    detail: str,
    online: bool = True,
    precautions: bool = True,
    sheet_url: str | None = None,
) -> dict:
    """reading is None for an offline device: values are shown as '--'."""
    temperature_text = f"{reading.temperature:.1f} °C" if reading else "-- °C"
    humidity_text = f"{reading.humidity:.1f} %" if reading else "-- %"
    value_color = "#101828" if reading else "#98A2B3"
    return {
        "type": "flex",
        "altText": f"{device.name}: {title}",
        "contents": {
            "type": "bubble",
            "size": "giga",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": color,
                "paddingAll": "15px",
                "contents": [{
                    "type": "text",
                    "text": title,
                    "weight": "bold",
                    "size": "lg",
                    "color": "#FFFFFF",
                    "wrap": True,
                }],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "md",
                "paddingAll": "18px",
                "contents": [
                    {
                        "type": "text",
                        "text": BRAND_HEADER,
                        "size": "xs",
                        "color": "#667085",
                        "weight": "bold",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": f"Location: {device.name}",
                        "size": "xl",
                        "color": "#0964e8",
                        "weight": "bold",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": f"Device ID: {device.id}",
                        "size": "xs",
                        "color": "#667085",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": temperature_text,
                        "size": "3xl",
                        "weight": "bold",
                        "color": value_color,
                    },
                    {
                        "type": "box",
                        "layout": "baseline",
                        "spacing": "sm",
                        "contents": [
                            {
                                "type": "text",
                                "text": "Humidity",
                                "size": "sm",
                                "color": "#667085",
                                "flex": 2,
                            },
                            {
                                "type": "text",
                                "text": humidity_text,
                                "size": "sm",
                                "weight": "bold",
                                "color": value_color,
                                "flex": 3,
                            },
                        ],
                    },
                    {
                        "type": "box",
                        "layout": "baseline",
                        "spacing": "sm",
                        "contents": [
                            {
                                "type": "text",
                                "text": "Connection",
                                "size": "sm",
                                "color": "#667085",
                                "flex": 2,
                            },
                            {
                                "type": "text",
                                "text": "ONLINE" if online else "OFFLINE",
                                "size": "sm",
                                "weight": "bold",
                                "color": COLOR_ONLINE if online else COLOR_OFFLINE,
                                "flex": 3,
                            },
                        ],
                    },
                    {"type": "separator", "margin": "md"},
                    {
                        "type": "text",
                        "text": detail,
                        "size": "sm",
                        "color": "#344054",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "size": "xs",
                        "color": "#98A2B3",
                        "margin": "md",
                    },
                    *_sheet_link(sheet_url),
                    *_precaution_items(precautions),
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "12px",
                "contents": [{
                    "type": "text",
                    "text": FOOTER_TEXT,
                    "size": "xs",
                    "color": "#667085",
                    "align": "center",
                }],
            },
        },
    }


def build_connectivity_flex(rows: Sequence[tuple[str, str, bool]]) -> dict:
    """One compact message for any number of devices: location, ID, ON/OFF only.
    Currently unused (connectivity notifications are silent by design) but kept
    ready if you later decide to enable them.
    """
    header_color = COLOR_OFFLINE if any(not online for _, _, online in rows) else COLOR_ONLINE

    items: list[dict] = []
    for index, (name, device_id, online) in enumerate(rows):
        if index:
            items.append({"type": "separator", "margin": "md"})
        items.append({
            "type": "box",
            "layout": "vertical",
            "spacing": "xs",
            "margin": "md" if index else "none",
            "contents": [
                {
                    "type": "box",
                    "layout": "baseline",
                    "contents": [
                        {
                            "type": "text",
                            "text": name,
                            "weight": "bold",
                            "size": "lg",
                            "color": "#0964e8",
                            "wrap": True,
                            "flex": 5,
                        },
                        {
                            "type": "text",
                            "text": "ON" if online else "OFF",
                            "weight": "bold",
                            "size": "lg",
                            "align": "end",
                            "color": COLOR_ONLINE if online else COLOR_OFFLINE,
                            "flex": 2,
                        },
                    ],
                },
                {
                    "type": "text",
                    "text": f"ID: {device_id}",
                    "size": "xs",
                    "color": "#667085",
                    "wrap": True,
                },
            ],
        })

    alt_text = ", ".join(f"{name} {'ON' if online else 'OFF'}" for name, _, online in rows)
    return {
        "type": "flex",
        "altText": f"Device status: {alt_text}"[:400],  # LINE limit
        "contents": {
            "type": "bubble",
            "size": "giga",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": header_color,
                "paddingAll": "15px",
                "contents": [{
                    "type": "text",
                    "text": "DEVICE STATUS ON/OFF",
                    "weight": "bold",
                    "size": "lg",
                    "color": "#FFFFFF",
                }],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "18px",
                "contents": items,
            },
        },
    }


class LineNotifier:
    def __init__(
        self, token: str, group_id: str,
        sheet_url: str | None = None, sheet_all: bool = False,
    ) -> None:
        self._group_id = group_id
        self._sheet_url = sheet_url
        self._sheet_all = sheet_all
        self._failing = False  # True while pushes are failing (for the recovery notice)
        self._session = requests.Session()
        self._session.headers.update({
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        })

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
        """Push a Flex Message. Return True only when LINE accepts it.

        episode/phase are accepted only to match the shared notifier interface.
        """
        # precautions=True marks real alerts; recovery/status only get the link with SHEET_LINK_ALL=1
        link = self._sheet_url if (precautions or self._sheet_all) else None
        return self._push(
            build_flex_message(device, title, color, reading, detail, online, precautions, link),
            f"{device.name} | {title}",
        )

    def _push(self, message: dict, label: str) -> bool:
        payload = {"to": self._group_id, "messages": [message]}
        try:
            response = self._session.post(
                LINE_PUSH_URL, json=payload, timeout=REQUEST_TIMEOUT
            )
        except requests.RequestException as error:
            self._failing = True
            print(f"LINE Connection Error [{label}]:", error)
            return False

        if response.status_code != 200:
            self._failing = True
            print(f"LINE Error [{label}]:", response.status_code, response.text)
            if response.status_code == 429:
                print("LINE rate/monthly message limit reached: alerts continue on other channels")
            return False

        if self._failing:
            self._failing = False
            print("LINE channel recovered: messages are being delivered again")
        print(f"LINE notification sent: {label}")
        return True

    def send_connectivity(self, rows: Sequence[tuple[str, str, bool]]) -> bool:
        """Push ONE message for all devices that changed ON/OFF. Rows: (location, ID, online)."""
        return self._push(build_connectivity_flex(rows), "Device status")