"""Entry point: python main.py"""
import sys

from app.config import load_settings
from app.monitor import run


def main() -> int:
    try:
        settings = load_settings()
    except ValueError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 1

    run(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
