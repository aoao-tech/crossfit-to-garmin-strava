"""Temporary: print how many of a day's classes the Even Yehuda booking app still lists, and their times.

Read only. Prints no class names and no booking details. Usage: python tools/boostapp_probe.py YYYY-MM-DD
"""

import sys
from datetime import date, datetime

from arbox_sync import boostapp_client as b
from arbox_sync import config


def main() -> None:
    day = date.fromisoformat(sys.argv[1])
    now = datetime.now(config.TIMEZONE).strftime("%H:%M")
    try:
        classes = b.BoostappClient(b.load_session()).classes(day)
    except Exception as exc:  # never fail the run, never print the library's message
        print(f"PROBE {now} Israel: could not read the app ({type(exc).__name__})")
        return
    times = sorted(f"{c.get('startTime', '')[:5]}-{c.get('endTime', '')[:5]}"
                   for c in classes if isinstance(c, dict) and c.get("startDate") == day.isoformat())
    print(f"PROBE {now} Israel: {len(times)} classes listed for {day}: {', '.join(times) or 'none'}")


if __name__ == "__main__":
    main()
