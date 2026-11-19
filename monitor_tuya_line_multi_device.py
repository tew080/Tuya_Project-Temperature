import os
import time
import requests
from datetime import datetime
from dotenv import load_dotenv
from tuya_connector import TuyaOpenAPI

load_dotenv()

# ─── Tuya Cloud Credentials ────────────────────────────────────────────
ACCESS_ID     = os.getenv("TUYA_ACCESS_ID")      # Access ID จาก Tuya IoT Platform
ACCESS_SECRET = os.getenv("TUYA_ACCESS_SECRET")  # Access Secret จาก Tuya IoT Platform
API_ENDPOINT  = os.getenv("TUYA_API_ENDPOINT")   # Endpoint เช่น https://openapi.tuyaus.com

# ─── LINE Messaging ─────────────────────────────────────────────────────────────────
LINE_TOKEN    = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")  # Channel Access Token ของ LINE Bot
LINE_GROUP_ID = os.getenv("LINE_GROUP_ID")              # Group ID ของห้องแชท LINE

# ─── Sensor Thresholds ────────────────────────────────────────────────────────────
TEMP_MIN  = 2.0   # อุณหภูมิต่ำสุดที่ยอมรับได้ (°C)
TEMP_MAX  = 8.0   # อุณหภูมิสูงสุดที่ยอมรับได้ (°C)
HUM_LIMIT = 80.0  # ความชื้นสัมพัทธ์สูงสุดที่ยอมรับได้ (%)

# ─── Timing ───────────────────────────────────────────────────────────────────────
INTERVAL        = 60      # ความถี่ในการอ่านค่าเซ็นเซอร์ (วินาที)
STATUS_INTERVAL = 2 * 60  # ความถี่ในการส่งรายงานสถานะ (วินาที) | production: 6 * 60 * 60

def load_devices():
    """Load up to 10 devices; keep compatibility with the existing .env."""
    devices = []
    seen_ids = set()

    for number in range(1, 11):
        if number == 1:
            device_id = os.getenv("TUYA_DEVICE_ID_1") or os.getenv("TUYA_DEVICE_ID")
            name = (
                os.getenv("TUYA_DEVICE_NAME_1")
                or os.getenv("TUYA_DEVICE_NAME")
                or os.getenv("LOCATION_NAME")
                or "T307 Device 1"
            )
        else:
            device_id = os.getenv(f"TUYA_DEVICE_ID_{number}")
            name = os.getenv(f"TUYA_DEVICE_NAME_{number}") or f"T307 Device {number}"

        if not device_id:
            continue

        device_id = device_id.strip()
        if device_id in seen_ids:
            raise ValueError(f"Duplicate Tuya Device ID found for device {number}")

        seen_ids.add(device_id)
        devices.append({"id": device_id, "name": name.strip()})

    if not devices:
        raise ValueError(
            "No Tuya devices configured. Set TUYA_DEVICE_ID (or TUYA_DEVICE_ID_1) "
            "and optionally TUYA_DEVICE_ID_2 through TUYA_DEVICE_ID_10 in .env."
        )
    return devices


required_settings = {
    "TUYA_ACCESS_ID": ACCESS_ID,
    "TUYA_ACCESS_SECRET": ACCESS_SECRET,
    "TUYA_API_ENDPOINT": API_ENDPOINT,
    "LINE_CHANNEL_ACCESS_TOKEN": LINE_TOKEN,
    "LINE_GROUP_ID": LINE_GROUP_ID,
}
missing = [key for key, value in required_settings.items() if not value]
if missing:
    raise ValueError("Missing .env settings: " + ", ".join(missing))

DEVICES = load_devices()
openapi = TuyaOpenAPI(API_ENDPOINT, ACCESS_ID, ACCESS_SECRET)


def send_flex(device, title, color, temperature, humidity, detail):
    """Send a LINE Flex Message. Return True only when LINE accepts it."""
    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_TOKEN}",
    }

    flex_message = {
        "type": "flex",
        "altText": f"{device['name']}: {title}",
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
                        "text": "T307 ENVIRONMENT MONITORING",
                        "size": "xs",
                        "color": "#667085",
                        "weight": "bold",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": f"Location: {device['name']}",
                        "size": "30px",
                        "color": "#0964e8",
                        "weight": "bold",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": f"Device ID: {device['id']}",
                        "size": "xs",
                        "color": "#667085",
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": f"{temperature:.1f} °C",
                        "size": "3xl",
                        "weight": "bold",
                        "color": "#101828",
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
                                "text": f"{humidity:.1f} %",
                                "size": "sm",
                                "weight": "bold",
                                "color": "#101828",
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
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "12px",
                "contents": [{
                    "type": "text",
                    "text": "Tuya T307 Monitoring System",
                    "size": "xs",
                    "color": "#667085",
                    "align": "center",
                }],
            },
        },
    }

    payload = {"to": LINE_GROUP_ID, "messages": [flex_message]}

    try:
        response = requests.post(
            url, headers=headers, json=payload, timeout=15
        )
        if response.status_code != 200:
            print(
                f"LINE Error [{device['name']}]:",
                response.status_code,
                response.text,
            )
            return False
        print(f"LINE notification sent: {device['name']} | {title}")
        return True
    except requests.RequestException as error:
        print(f"LINE Connection Error [{device['name']}]:", error)
        return False


def read_sensor(device_id):
    """Read temperature and humidity from one T307."""
    path = f"/v1.0/iot-03/devices/{device_id}/status"
    response = openapi.get(path, {})

    if not response or not response.get("success"):
        print(f"Tuya API Error [{device_id}]:", response)

        if response and response.get("code") == 1010:
            print("Tuya token invalid. Reconnecting to Tuya Cloud...")
            try:
                res = openapi.connect()
                if not res or not res.get("success"):
                    print(f"Tuya reconnect failed [{device_id}]:", res)
                    return None
                response = openapi.get(path, {})
            except Exception as error:
                print(f"Tuya reconnect failed [{device_id}]:", error)
                return None

        if not response or not response.get("success"):
            print(f"Unable to read sensor [{device_id}].")
            return None

    values = {
        item.get("code"): item.get("value")
        for item in response.get("result", [])
    }
    temp = values.get("va_temperature")
    hum = values.get("va_humidity")

    if temp is None or hum is None:
        print(f"Sensor data is incomplete [{device_id}]:", values)
        return None

    try:
        return float(temp) / 10.0, float(hum) / 10.0
    except (TypeError, ValueError) as error:
        print(f"Invalid sensor values [{device_id}]:", error)
        return None


def process_device(device, state, temperature, humidity):
    """Process alerts and report timer independently for each device."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(
        f"{now} | {device['name']} | Temperature: {temperature:.1f} C"
        f" | Humidity: {humidity:.1f} %"
    )

    if temperature < TEMP_MIN and not state["temp_low_alert"]:
        if send_flex(
            device, "TEMPERATURE TOO LOW", "#175CD3", temperature, humidity,
            f"Temperature is below {TEMP_MIN:.1f} C. "
            f"Allowed range: {TEMP_MIN:.1f}-{TEMP_MAX:.1f} C",
        ):
            state["temp_low_alert"] = True
    elif temperature >= TEMP_MIN and state["temp_low_alert"]:
        if send_flex(
            device, "TEMPERATURE RECOVERED", "#027A48", temperature, humidity,
            "Temperature has returned above the minimum limit.",
        ):
            state["temp_low_alert"] = False

    if temperature > TEMP_MAX and not state["temp_high_alert"]:
        if send_flex(
            device, "TEMPERATURE TOO HIGH", "#B42318", temperature, humidity,
            f"Temperature exceeds {TEMP_MAX:.1f} C. "
            f"Allowed range: {TEMP_MIN:.1f}-{TEMP_MAX:.1f} C",
        ):
            state["temp_high_alert"] = True
    elif temperature <= TEMP_MAX and state["temp_high_alert"]:
        if send_flex(
            device, "TEMPERATURE RECOVERED", "#027A48", temperature, humidity,
            "Temperature has returned below the maximum limit.",
        ):
            state["temp_high_alert"] = False

    if humidity > HUM_LIMIT and not state["hum_alert"]:
        if send_flex(
            device, "HUMIDITY TOO HIGH", "#B54708", temperature, humidity,
            f"Humidity exceeds the limit of {HUM_LIMIT:.1f} %.",
        ):
            state["hum_alert"] = True
    elif humidity <= HUM_LIMIT and state["hum_alert"]:
        if send_flex(
            device, "HUMIDITY RECOVERED", "#027A48", temperature, humidity,
            "Humidity has returned to the normal range.",
        ):
            state["hum_alert"] = False

    # Periodic report: sent even if this device has abnormal readings.
    status_detail = "All values are within the configured limits."
    status_color = "#027A48"

    if temperature > TEMP_MAX:
        status_detail = "Temperature is above the configured limit."
        status_color = "#D92D20"
    elif temperature < TEMP_MIN:
        status_detail = "Temperature is below the configured limit."
        status_color = "#D92D20"
    elif humidity > HUM_LIMIT:
        status_detail = "Humidity is above the configured limit."
        status_color = "#D97706"

    if time.monotonic() - state["last_status_sent"] >= STATUS_INTERVAL:
        if send_flex(
            device, "TEMPERATURE STATUS REPORT", status_color,
            temperature, humidity, status_detail,
        ):
            state["last_status_sent"] = time.monotonic()


def main():
    print("Connecting to Tuya Cloud...")
    openapi.connect()
    print("Connected successfully!")
    print("LINE destination: Group chat")
    print(f"Configured devices: {len(DEVICES)}")

    device_states = {
        device["id"]: {
            "temp_low_alert": False,
            "temp_high_alert": False,
            "hum_alert": False,
            "last_status_sent": time.monotonic(),
        }
        for device in DEVICES
    }

    for index, device in enumerate(DEVICES, start=1):
        print(f"Device {index}: {device['name']} | ID: {device['id']}")

    print("Multi-device monitoring started. Press Ctrl+C to stop.")

    while True:
        try:
            for device in DEVICES:
                result = read_sensor(device["id"])
                if result is None:
                    # A failed device read does not stop monitoring other devices.
                    continue

                temperature, humidity = result
                process_device(
                    device,
                    device_states[device["id"]],
                    temperature,
                    humidity,
                )

            time.sleep(INTERVAL)

        except KeyboardInterrupt:
            print("\nMonitoring stopped.")
            break
        except Exception as error:
            print("Monitoring Error:", error)
            time.sleep(INTERVAL)


if __name__ == "__main__":
    main()