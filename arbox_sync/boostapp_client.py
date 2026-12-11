"""Boostapp booking check: did you book a class at a Boostapp box on a given day?

Some boxes take bookings in a Boostapp app, which is a thin shell around the
app.boostapp.co.il website. One call lists the box's classes from today onward, each with
`isClientRegistered`. Classes that are over drop off that list, so for a past day the answer
is "can't tell" (None), never "not booked".

Login is by SMS code in the app. It sets a long-lived `login_...` cookie (about a year), and
that cookie alone is all a script needs. It is kept together with the box's code as JSON:
{"cookie": "login_<id>=<value>", "box": "<box code>"}. Never logged or printed.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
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


def class_names(classes: Any, day: date) -> list[str]:
    """The name of every class on `day` ("" where the class has no name)."""
    return [str(item.get("className") or "").strip() for item in (classes or [])
            if isinstance(item, dict) and item.get("startDate") == day.isoformat()]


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
    def __init__(self, session: dict[str, str], http: Any = None) -> None:
        self._http = http or requests.Session()
        self._http.headers["user-agent"] = _USER_AGENT
        name, _, value = session["cookie"].partition("=")
        self._http.cookies.set(name, value, domain=config.BOOSTAPP_COOKIE_DOMAIN, path="/")
        self._box = session["box"]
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

    def class_names(self, day: date) -> list[str]:
        """The names of all classes on `day` (read only, today and later)."""
        return class_names(self.classes(day), day)

    def was_booked(self, day: date, today: date | None = None) -> bool | None:
        """Booked a class on `day`? None (can't tell) for past days: the app has no history."""
        today = today or datetime.now(config.TIMEZONE).date()
        if day < today:
            return None
        return booked_on(self.classes(day), day)

    def booked_class(self, day: date, today: date | None = None) -> str | None:
        """The name of the class you booked on `day`. None for past days: the app has no history."""
        today = today or datetime.now(config.TIMEZONE).date()
        if day < today:
            return None
        return booked_class_name(self.classes(day), day)
