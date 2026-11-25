"""Export the local record spool to CSV (permanent local copy of all data).

  python export_spool.py readings.csv                 # all readings
  python export_spool.py events.csv events            # all events
  python export_spool.py out.csv readings 2026-11-01  # from a date (YYYY-MM-DD)
"""
import csv
import json
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "spool.db"
COLUMNS = {
    "readings": ["ts", "location", "device_id", "temperature", "humidity", "status"],
    "events": ["ts", "location", "device_id", "event", "temperature", "humidity", "detail"],
}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    out = sys.argv[1]
    kind = sys.argv[2] if len(sys.argv) > 2 else "readings"
    since = sys.argv[3] if len(sys.argv) > 3 else ""
    if kind not in COLUMNS:
        print("kind must be 'readings' or 'events'")
        return 1
    db = sqlite3.connect(str(DB))
    rows = db.execute("SELECT payload FROM records WHERE kind = ? ORDER BY id", (kind,))
    count = 0
    with open(out, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS[kind])
        for (payload,) in rows:
            record = json.loads(payload)
            if since and record["ts"] < since:
                continue
            writer.writerow([record.get(column) for column in COLUMNS[kind]])
            count += 1
    print(f"{count} rows written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())