"""Entry point: python main.py"""
import atexit
import logging
import logging.handlers
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent  # logs / lock / data never depend on the CWD
LOG_DIR = BASE_DIR / "log"


# monitor.log keeps: startup success and errors/warnings.
# Alert notifications, status reports and routine readings are dropped from the file only.
_NOTIFICATION_SENT = "notification sent:"
# Success / recovery lines: startup, reconnects, and services that came back.
_STARTUP_MARKERS = (
    "connected successfully!",
    "reconnected successfully!",
    "multi-device monitoring started",
    "alarm state restored",
    "heartbeat recovered",
    "google sheets connected",
    "apps script connected",
    "recovered",
    "available again",
    "readable again",
    # button audit trail (Telegram)
    "acknowledged:",
    "step done:",
    "action acknowledged:",
    "button press from unregistered",
    "local spool backlog",
)
# Problem lines: any failure, degraded state or unexpected condition.
_ERROR_MARKERS = (
    "error", "failed", "unavailable", "unable", "invalid", "incomplete",
    "missing", "not found", "unauthorized", "no devices readable", "dropping",
    "could not", "timed out", "timeout", "exception", "refused", "traceback",
    "connection lost", "retry in", "cannot read", "another monitor instance",
    "spool",
)


class _ImportantOnlyFilter(logging.Filter):
    """Decide which records are written to the log file."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        message = record.getMessage().lower()
        if _NOTIFICATION_SENT in message:
            return False  # alert pushes (incl. [RECOVERED] tags) are never logged to the file
        if any(marker in message for marker in _STARTUP_MARKERS):
            return True
        if any(marker in message for marker in _ERROR_MARKERS):
            return True
        return False


class _LogStream:
    """Replacement for sys.stdout/stderr when there is no console.

    print() writes its pieces separately ("Monitoring Error:", " ", error, "\\n"),
    so each piece is buffered until a newline and logged as one complete line.
    Otherwise the filter would judge fragments and drop the error text.
    """

    def __init__(self) -> None:
        self._buffer = ""

    def write(self, msg: str) -> None:
        self._buffer += msg
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._emit(line)

    def flush(self) -> None:
        if self._buffer.strip():
            self._emit(self._buffer)
        self._buffer = ""

    @staticmethod
    def _emit(line: str) -> None:
        line = line.strip()
        if line:
            try:
                logging.info(line)
            except Exception:
                pass  # disk full / handler closed: swallow to avoid cascade


def _setup_logging() -> None:
    """Route all print() / stderr → rotating log file (10 MB × 5 files = 50 MB max).

    pythonw.exe has no console: without this every print() disappears.
    When a real terminal IS attached (interactive dev run), output goes to both
    the console AND the log file so nothing is lost either way.
    """
    try:
        LOG_DIR.mkdir(exist_ok=True)
    except OSError as exc:
        # Can't create log dir (permissions?); fall back to whatever stdout we have.
        print(f"WARNING: could not create log directory: {exc}", file=sys.stderr)
        return

    file_handler = logging.handlers.RotatingFileHandler(
        str(LOG_DIR / "monitor.log"),
        maxBytes=10 * 1024 * 1024,  # 10 MB per file
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    )

    file_handler.addFilter(_ImportantOnlyFilter())  # console below is not filtered

    handlers: list[logging.Handler] = [file_handler]

    # Keep console output when running from a terminal (development / manual start).
    try:
        has_terminal = sys.stdout.isatty()
    except Exception:
        has_terminal = False

    if has_terminal:
        console = logging.StreamHandler(sys.__stdout__)
        console.setFormatter(logging.Formatter("%(message)s"))
        handlers.append(console)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in handlers:
        root.addHandler(h)

    if not has_terminal:
        # pythonw.exe / headless: redirect print() → rotating log file.
        stream = _LogStream()
        sys.stdout = stream
        sys.stderr = stream
        atexit.register(stream.flush)  # write a last partial line on exit


def main() -> int:
    _setup_logging()

    from app.config import load_settings
    from app.monitor import run
    from app.singleton import acquire_lock

    # Keep a reference for the whole run: the lock is released when the process exits.
    instance_lock = acquire_lock(BASE_DIR / "data" / "monitor.lock")
    if instance_lock is None:
        logging.error("Another monitor instance is already running - exiting.")
        return 2

    try:
        settings = load_settings()
    except ValueError as error:
        logging.error("Configuration error: %s", error)
        return 1

    run(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())