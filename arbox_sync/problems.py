"""Everything that failed in one run, named by system and by part.

The run fails at the end with one line per problem, so the GitHub failure email says exactly
which system broke (Garmin, Arbox, Even Yehuda workouts, Even Yehuda registration, Strava) and
what failed there. Lines carry no dates, names, tokens or workout text: the logs are public.
"""

from __future__ import annotations

import os
from collections import Counter
from datetime import date
from dataclasses import dataclass

GARMIN = "Garmin"
ARBOX = "Arbox"
EY_WORKOUTS = "Even Yehuda workouts (the CrossFitEY WOD site)"
EY_REGISTRATION = "Even Yehuda registration (the Boostapp booking app)"
STRAVA = "Strava"


@dataclass(frozen=True)
class Problem:
    system: str
    part: str
    what: str
    login: bool = False  # a login that was rejected, expired or isn't saved

    def line(self, times: int = 1) -> str:
        days = f" ({times} times this run)" if times > 1 else ""
        return f"{self.system}: {self.part} failed: {self.what}{days}"


def describe(exc: BaseException) -> tuple[str, bool]:
    """What went wrong, in words safe for public logs, and whether it is a login problem.

    Our own clients' messages are written to be safe (HTTP codes and re-login steps only).
    Anything raised by a library is named by its type only: its message may hold secrets.
    """
    ours = type(exc).__module__.startswith("arbox_sync") or type(exc) is RuntimeError
    login = type(exc).__name__.endswith("AuthError")
    if ours and str(exc):
        return str(exc), login
    return f"unexpected error ({type(exc).__name__})", login


class Problems:
    def __init__(self) -> None:
        self._seen: Counter[Problem] = Counter()
        self._days: dict[Problem, set[date]] = {}

    def add(self, system: str, part: str, what: str, *, login: bool = False, day: date | None = None) -> None:
        """`day`: the day this problem is about, for a problem that stays the same on every run (a lost day)."""
        problem = Problem(system, part, what, login)
        self._seen[problem] += 1
        if day is not None:
            self._days.setdefault(problem, set()).add(day)

    def failed(self, system: str, part: str, exc: BaseException) -> None:
        what, login = describe(exc)
        self.add(system, part, what, login=login)

    def extend(self, other: Problems) -> None:
        self._seen.update(other._seen)
        for problem, days in other._days.items():
            self._days.setdefault(problem, set()).update(days)

    def days(self) -> set[date]:
        """Every day a problem was tied to."""
        return set().union(*self._days.values()) if self._days else set()

    def without_reported(self, reported: set[date]) -> tuple[Problems, int]:
        """The problems still worth an email, and how many were left out.

        A problem is left out only when it is tied to days and an earlier run already emailed
        about every one of them, so a lost day fails one run, not every run until it leaves the
        look-back. Problems tied to no day (a login, a site that's down) are always kept.
        """
        kept, left_out = Problems(), 0
        for problem, times in self._seen.items():
            days = self._days.get(problem)
            if days and days <= reported:
                left_out += 1
                continue
            kept._seen[problem] = times
            if days:
                kept._days[problem] = set(days)
        return kept, left_out

    def __bool__(self) -> bool:
        return bool(self._seen)

    def __len__(self) -> int:
        return len(self._seen)

    @property
    def login(self) -> bool:
        return any(p.login for p in self._seen)

    def systems(self) -> list[str]:
        return list(dict.fromkeys(p.system for p in self._seen))

    def items(self) -> list[tuple[Problem, int]]:
        return list(self._seen.items())

    def lines(self) -> list[str]:
        return [p.line(n) for p, n in self._seen.items()]


def _escape(text: str, *, prop: bool = False) -> str:
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        text = text.replace(":", "%3A").replace(",", "%2C")
    return text


def in_github_actions() -> bool:
    return os.getenv("GITHUB_ACTIONS") == "true"
