"""Boostapp booking check: did you book a class at a Boostapp box on a given day?

Some boxes take bookings in a Boostapp app, which is a thin shell around the
app.boostapp.co.il website. One call lists the box's classes from today onward, each with
`isClientRegistered`. A day drops off that list once its last class is over, which is before the night's sync.
So your registration is saved earlier in the evening (`boostapp save`, a small JSON of
{date: {"booked": true/false, "class": name}}) and read from there once the app no longer lists
the day. With nothing saved, a day the app doesn't list is "can't tell" (None), never "not booked".

Login is by SMS code in the app. It sets a long-lived `login_...` cookie (about a year), and
that cookie alone is all a script needs. It is kept together with the box's code as JSON:
{"cookie": "login_<id>=<value>", "box": "<box code>"}. Never logged or printed.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from arbox_sync import config

RELOGIN_HINT = (
    "Log in to the box's app again, copy the new login cookie, run "
    "`python -m arbox_sync boostapp login` and update the BOOSTAPP_SESSION secret."
)
LOGIN_COOKIE_PREFIX = "login_"
_USER_AGENT = "crossfit-to-garmin-strava"


class BoostappAuthError(Exception):
    """Boostapp login missing, malformed, expired or rejected."""


def booked_on(classes: Any, day: date) -> bool | None:
    """True if you booked a class on `day`, False if that day is listed but not booked,
    None (can't tell) if the list has no classes that day."""
    wanted = day.isoformat()
    on_day = [c for c in (classes or []) if isinstance(c, dict) and c.get("startDate") == wanted]
    if not on_day:
        return None
    return any(c.get("isClientRegistered") is True for c in on_day)


def booked_class_name(classes: Any, day: date) -> str | None:
    """The name of the one class you booked on `day`, or None (none, two, or no name)."""
    wanted = day.isoformat()
    booked = [c for c in (classes or []) if isinstance(c, dict) and c.get("startDate") == wanted
              and c.get("isClientRegistered") is True]
    if len(booked) != 1:
        return None
    name = booked[0].get("className")
    return name.strip() if isinstance(name, str) and name.strip() else None


def day_answer(classes: Any, day: date) -> dict | None:
    """What to save for `day`: {"booked": bool, "class": name or None}, or None if the day isn't listed."""
    booked = booked_on(classes, day)
    if booked is None:
        return None
    return {"booked": booked, "class": booked_class_name(classes, day) if booked else None}


def record_day(saved: dict, classes: Any, day: date, keep_days: int | None = None) -> dict:
    """`saved` with `day`'s answer added (when the app lists the day) and old days dropped.

    A registration seen once stays: a later save that doesn't show it (the class is over, or the app
    is slow) never turns it back into "not booked".
    """
    keep_days = config.BOOSTAPP_BOOKINGS_KEEP_DAYS if keep_days is None else keep_days
    out = dict(saved)
    answer = day_answer(classes, day)
    earlier = out.get(day.isoformat())
    if answer is not None and not (earlier and earlier["booked"] and not answer["booked"]):
        out[day.isoformat()] = answer
    oldest = (day - timedelta(days=keep_days)).isoformat()
    return {k: v for k, v in sorted(out.items()) if k >= oldest}


def _valid_answer(value: Any) -> bool:
    return (isinstance(value, dict) and isinstance(value.get("booked"), bool)
            and (value.get("class") is None or isinstance(value.get("class"), str)))


def parse_bookings(text: str) -> dict:
    """Saved registrations, keeping only well-formed days. Anything unreadable counts as nothing saved."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in data.items():
        try:
            date.fromisoformat(key)
        except (TypeError, ValueError):
            continue
        if _valid_answer(value):
            out[key] = {"booked": value["booked"], "class": value.get("class")}
    return out


def load_bookings(path: Path | None = None) -> dict:
    booking_file = Path(path or config.boostapp_bookings_path())
    if not booking_file.is_file():
        return {}
    return parse_bookings(booking_file.read_text(encoding="utf-8"))


def save_bookings(saved: dict, path: Path | None = None) -> Path:
    booking_file = Path(path or config.boostapp_bookings_path())
    booking_file.parent.mkdir(parents=True, exist_ok=True)
    booking_file.write_text(json.dumps(saved, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    try:
        booking_file.chmod(0o600)
    except OSError:
        pass
    return booking_file


def login_cookie(raw: str) -> str | None:
    """The `login_...=value` pair from a pasted cookie or Cookie header, else None."""
    text = raw.strip()
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):]
    for part in text.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and value and name.startswith(LOGIN_COOKIE_PREFIX):
            return f"{name}={value}"
    return None


def parse_session(text: str) -> dict[str, str]:
    """Validate a saved session. Errors never echo the value."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        data = None
    cookie = data.get("cookie") if isinstance(data, dict) else None
    box = data.get("box") if isinstance(data, dict) else None
    if not (isinstance(cookie, str) and "=" in cookie and isinstance(box, str) and box.strip()):
        raise BoostappAuthError(f"The saved Boostapp login is malformed. {RELOGIN_HINT}")
    return {"cookie": cookie, "box": box}


def load_session(path: Path | None = None) -> dict[str, str]:
    """BOOSTAPP_SESSION env var wins over the local session file."""
    env = os.getenv("BOOSTAPP_SESSION", "").strip()
    if env:
        return parse_session(env)
    session_file = Path(path or config.boostapp_session_path())
    if session_file.is_file():
        return parse_session(session_file.read_text(encoding="utf-8").strip())
    raise BoostappAuthError(f"No Boostapp login found. {RELOGIN_HINT}")


def save_session(session: dict[str, str], path: Path | None = None) -> Path:
    session_file = Path(path or config.boostapp_session_path())
    session_file.parent.mkdir(parents=True, exist_ok=True)
    session_file.write_text(json.dumps(session), encoding="utf-8")
    try:
        session_file.chmod(0o600)
    except OSError:
        pass
    return session_file


class BoostappClient:
    def __init__(self, session: dict[str, str], http: Any = None, saved: dict | None = None) -> None:
        self._http = http or requests.Session()
        self._http.headers["user-agent"] = _USER_AGENT
        name, _, value = session["cookie"].partition("=")
        self._http.cookies.set(name, value, domain=config.BOOSTAPP_COOKIE_DOMAIN, path="/")
        self._box = session["box"]
        self._saved = saved or {}  # registrations saved earlier, used once the app drops a day
        self.auth_failed = False

    def classes(self, day: date) -> list[dict]:
        """The box's class list, starting `day` (the site may return today onward)."""
        try:
            resp = self._http.post(
                f"{config.BOOSTAPP_BASE}/controllerAction/OrderClasses.php",
                json={"getUrl": self._box, "action": "getClassesData", "start_date": day.isoformat(),
                      "end_date": day.isoformat(), "sessionRequire": True},
                timeout=config.HTTP_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"Boostapp request failed ({type(exc).__name__})") from None
        if resp.status_code != 200:
            raise RuntimeError(f"Boostapp classes failed with HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError:
            raise RuntimeError("Boostapp classes returned something other than JSON") from None
        if not (isinstance(payload, dict) and payload.get("success") is True):
            self.auth_failed = True
            raise BoostappAuthError(f"Boostapp rejected the saved login. {RELOGIN_HINT}")
        data = payload.get("data")
        return list(data.get("classes") or []) if isinstance(data, dict) else []

    def _saved_yes(self, day: date) -> dict | None:
        saved = self._saved.get(day.isoformat())
        return saved if saved and saved["booked"] else None

    def was_booked(self, day: date, today: date | None = None) -> bool | None:
        """Booked a class on `day`? A saved registration counts, even when the app no longer shows it.
        Otherwise the app's answer while it lists the day, then the saved one. None (can't tell)
        when neither has the day."""
        today = today or datetime.now(config.TIMEZONE).date()
        if self._saved_yes(day):
            return True
        if day >= today:
            live = booked_on(self.classes(day), day)
            if live is not None:
                return live
        saved = self._saved.get(day.isoformat())
        return saved["booked"] if saved else None

    def booked_class(self, day: date, today: date | None = None) -> str | None:
        """The name of the class you booked on `day`: the saved registration, else from the app while it lists the day."""
        today = today or datetime.now(config.TIMEZONE).date()
        if saved := self._saved_yes(day):
            return saved["class"]
        if day >= today:
            classes = self.classes(day)
            if booked_on(classes, day) is not None:
                return booked_class_name(classes, day)
        saved = self._saved.get(day.isoformat())
        return saved["class"] if saved else None
