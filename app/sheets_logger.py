"""Google Sheets backend using the Sheets API + a service account (gspread).

Alternative to apps_script_logger.py; both share BufferedLogger.
"""
from __future__ import annotations

from typing import Sequence

from .data_logger import EVENTS, READINGS, BufferedLogger
from .models import Device

READINGS_SHEET = "Readings"
EVENTS_SHEET = "Events"
REPORT_SHEET = "Report"

READINGS_HEADER = [
    "Timestamp", "Location", "Device ID", "Temperature (°C)", "Humidity (%)", "Status",
]
EVENTS_HEADER = [
    "Timestamp", "Location", "Device ID", "Event", "Temperature (°C)", "Humidity (%)", "Detail",
]
REPORT_HEADER = [
    "Location", "Device ID", "Samples",
    "Min Temp (°C)", "Max Temp (°C)", "Avg Temp (°C)",
    "Min Hum (%)", "Max Hum (%)", "Avg Hum (%)", "Alerts", "Offline Events",
]
REPORT_HEADER_ROW = 5
REPORT_FIRST_ROW = 6
REPORT_MAX_ROWS = 100

TS_FORMAT = "%Y-%m-%d %H:%M:%S"
API_TIMEOUT = 15      # seconds per Sheets API request


def _text(value: object) -> str:
    """Force a cell to be stored as text (also blocks formula injection)."""
    return "'" + str(value)


def _num(value: float | None) -> float | str:
    """Blank cell for a missing value (offline device)."""
    return "" if value is None else value


class SheetsLogger(BufferedLogger):
    """Google Sheets logging through the Sheets API with a service account."""

    NAME = "Google Sheets"

    def __init__(
        self,
        sheet_id: str,
        credentials_file: str,
        devices: Sequence[Device],
        log_interval: int,
    ) -> None:
        super().__init__(devices, log_interval)
        self._sheet_id = sheet_id
        self._credentials_file = credentials_file
        self._readings_ws = None
        self._events_ws = None

    def _connect(self) -> None:
        import gspread

        client = gspread.service_account(filename=self._credentials_file)
        client.set_timeout(API_TIMEOUT)
        spreadsheet = client.open_by_key(self._sheet_id)

        self._readings_ws = self._ensure_sheet(
            gspread, spreadsheet, READINGS_SHEET, READINGS_HEADER
        )
        self._events_ws = self._ensure_sheet(
            gspread, spreadsheet, EVENTS_SHEET, EVENTS_HEADER
        )
        self._ensure_report(gspread, spreadsheet)
        print(f"Google Sheets connected: {spreadsheet.title}")

    def _send(self, kind: str, records: list[dict], batch_id: str) -> None:
        from gspread.utils import InsertDataOption, ValueInputOption

        def ts(r: dict) -> str:
            return r["ts"].strftime(TS_FORMAT)

        if kind == READINGS:
            worksheet = self._readings_ws
            rows = [
                [ts(r), _text(r["location"]), _text(r["device_id"]),
                 _num(r["temperature"]), _num(r["humidity"]), r["status"]]
                for r in records
            ]
        else:
            worksheet = self._events_ws
            rows = [
                [ts(r), _text(r["location"]), _text(r["device_id"]), _text(r["event"]),
                 _num(r["temperature"]), _num(r["humidity"]), _text(r["detail"])]
                for r in records
            ]
        worksheet.append_rows(
            rows,
            value_input_option=ValueInputOption.user_entered,
            insert_data_option=InsertDataOption.insert_rows,
            table_range="A1",
        )

    @staticmethod
    def _ensure_sheet(gspread, spreadsheet, title: str, header: list[str]):
        created = False
        try:
            worksheet = spreadsheet.worksheet(title)
        except gspread.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title=title, rows=1000, cols=len(header))
            created = True

        if not worksheet.row_values(1):  # new sheet, or header write failed earlier
            worksheet.update(values=[header], range_name="A1", raw=False)
            worksheet.freeze(rows=1)
        if created:
            try:
                worksheet.format("A2:A", {
                    "numberFormat": {"type": "DATE_TIME", "pattern": "yyyy-mm-dd hh:mm:ss"}
                })
            except Exception as error:  # cosmetic only
                print(f"Could not format {title} timestamp column:", error)
        return worksheet

    def _ensure_report(self, gspread, spreadsheet) -> None:
        """Report sheet: editable From/To cells + per-device summary formulas."""
        created = False
        try:
            worksheet = spreadsheet.worksheet(REPORT_SHEET)
        except gspread.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(
                title=REPORT_SHEET, rows=REPORT_MAX_ROWS + REPORT_FIRST_ROW, cols=len(REPORT_HEADER)
            )
            created = True

        if created:  # never overwrite the range the user edited
            worksheet.update(
                values=[
                    ["From", "=TODAY()"],
                    ["To", "=NOW()"],
                    ["Edit From / To (date-time) to change the report range."],
                ],
                range_name="A1:B3",
                raw=False,
            )
            worksheet.format("B1:B2", {
                "numberFormat": {"type": "DATE_TIME", "pattern": "yyyy-mm-dd hh:mm:ss"}
            })
            worksheet.freeze(rows=REPORT_HEADER_ROW)

        if worksheet.col_count < len(REPORT_HEADER):  # tab created by an older version
            worksheet.resize(cols=len(REPORT_HEADER))
        last_col = chr(ord("A") + len(REPORT_HEADER) - 1)
        worksheet.update(
            values=[REPORT_HEADER], range_name=f"A{REPORT_HEADER_ROW}", raw=False
        )
        worksheet.batch_clear([
            f"A{REPORT_FIRST_ROW}:{last_col}{REPORT_FIRST_ROW + REPORT_MAX_ROWS - 1}"
        ])
        rows = [
            self._report_row(device, REPORT_FIRST_ROW + index)
            for index, device in enumerate(self._devices[:REPORT_MAX_ROWS])
        ]
        worksheet.update(values=rows, range_name=f"A{REPORT_FIRST_ROW}", raw=False)

    @staticmethod
    def _report_row(device: Device, r: int) -> list[str]:
        def readings(value_col: str | None) -> str:
            span = (
                f'Readings!$A:$A,">="&$B$1,Readings!$A:$A,"<="&$B$2,'
                f'Readings!$C:$C,$B{r},Readings!$F:$F,"<>OFFLINE"'
            )
            return span if value_col is None else f"Readings!${value_col}:${value_col},{span}"

        def agg(fn: str, col: str) -> str:
            return f'=IF($C{r}=0,"-",{fn}({readings(col)}))'

        events = (
            f'Events!$A:$A,">="&$B$1,Events!$A:$A,"<="&$B$2,'
            f'Events!$C:$C,$B{r},Events!$D:$D,"*TOO*"'
        )
        return [
            _text(device.name),
            _text(device.id),
            f"=COUNTIFS({readings(None)})",
            agg("MINIFS", "D"), agg("MAXIFS", "D"), agg("AVERAGEIFS", "D"),
            agg("MINIFS", "E"), agg("MAXIFS", "E"), agg("AVERAGEIFS", "E"),
            f"=COUNTIFS({events})",
            f'=COUNTIFS(Events!$A:$A,">="&$B$1,Events!$A:$A,"<="&$B$2,'
            f'Events!$C:$C,$B{r},Events!$D:$D,"DEVICE OFFLINE")',
        ]