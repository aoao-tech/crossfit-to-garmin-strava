"""Sync logic: Garmin decides whether there was training, your bookings decide the box.

Rules (pure functions, tested without network):
- No HIIT activity on a day means no training: no box is contacted. Cardio is never touched.
- With more than one box, the box you booked decides whose WOD is written. If that isn't
  clear (no booking found, a check failed, booked twice), nothing is written: never a guess.
- More than one training activity on a day: the HIIT is the class. With no single HIIT among
  them, change nothing and report AMBIGUOUS.
- The class you booked decides the activity type (config.CLASS_NAME_TYPES): a Strongman class
  becomes Strength Training, a Mobility class becomes Mobility, and gets the class name as its
  title. Any other class, or a class whose name isn't known, stays HIIT with the usual title.
  A Strongman or Mobility class still gets its type and title when the box posted no WOD for it.
- A class the box marks as not a WOD class (Open Box at Even Yehuda) is left alone: no WOD, no type,
  no title, on Garmin and Strava, and it never fails the run.
- An activity already carrying the sync marker, or one the user renamed or described by hand,
  is never touched (idempotent, never overwrites manual edits).
- The day's WOD is resolved once and written to every destination (Garmin, and Strava when
  set up). Each destination applies the rules above on its own, so a day already done on
  Garmin can still be filled in on Strava, and a Strava problem never stops the Garmin sync.
- Anything that fails is recorded by system and part (problems.Problems) and the run goes on
  with the next day. The command line then fails the run with one line per problem.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Callable, Sequence

from arbox_sync import config
from arbox_sync import problems as P
from arbox_sync.arbox_client import Section, Wod
from arbox_sync.garmin_client import Activity
from arbox_sync.strava_client import StravaAuthError, find_match

logger = logging.getLogger(__name__)


class Outcome(str, Enum):
    NO_TRAINING = "no_training"
    AMBIGUOUS = "ambiguous"
    MATCH = "match"
    SKIPPED = "skipped"
    NO_BOX = "no_box"  # training, but which box isn't clear (or the empty default box): nothing written
    NO_WOD = "no_wod"
    SKIPPED_CLASS = "skipped_class"  # a class that isn't a WOD class (Open Box): left alone
    ERROR = "error"  # a system failed for this day (see the problem lines): nothing written
    WOULD_UPDATE = "would_update"
    UPDATED = "updated"


class StravaOutcome(str, Enum):
    NOT_FOUND = "strava_not_found"  # Strava hasn't received this activity yet; a later run catches it
    SKIPPED = "strava_skipped"
    SKIPPED_CLASS = "strava_skipped_class"
    NO_WOD = "strava_no_wod"
    WOULD_UPDATE = "strava_would_update"
    UPDATED = "strava_updated"
    ERROR = "strava_error"
    AUTH_FAILED = "strava_auth_failed"


@dataclass(frozen=True)
class Update:
    activity_id: int
    name: str
    description: str
    type_key: str | None = None  # None: leave the activity type as it is


def select_activity(activities: tuple[Activity, ...]) -> tuple[Activity | None, Outcome]:
    training = [a for a in activities if a.type_key in config.TRAINING_TYPE_KEYS]
    if not training:
        return None, Outcome.NO_TRAINING
    if len(training) > 1:
        # A HIIT next to another training type is the class: the other one is left alone.
        hiits = [a for a in training if a.type_key == config.CLASS_TYPE_KEY]
        if len(hiits) != 1:
            return None, Outcome.AMBIGUOUS
        return hiits[0], Outcome.MATCH
    return training[0], Outcome.MATCH


def is_default_name(name: str) -> bool:
    return name.strip().lower().endswith(config.DEFAULT_NAME_SUFFIXES)


def has_sync_marker(description: str) -> bool:
    """True if this tool already wrote the description (current or legacy marker)."""
    return any(m in description for m in (config.SYNC_MARKER, *config.LEGACY_SYNC_MARKERS))


def is_untouched_text(name: str, description: str) -> bool:
    """Still exactly as the watch/app created it: default name and no description."""
    return not description.strip() and is_default_name(name)


def is_untouched(activity: Activity) -> bool:
    return is_untouched_text(activity.name, activity.description)


def class_type(class_name: str | None) -> str | None:
    """The Garmin type for the class you booked, or None to keep HIIT."""
    name = config.loose(class_name or "")
    for word, type_key in config.CLASS_NAME_TYPES:
        if word in name:
            return type_key
    for word, type_key in config.CLASS_NAME_TYPES:  # then one typo, only for long words
        if len(word) >= TYPO_MIN_LENGTH and _close_inside(word, name):
            return type_key
    return None


# Words this long tolerate one wrong, missing or extra letter ("mobiliti", "stongman"). Shorter
# words must match exactly, so an ordinary class name never matches by accident.
TYPO_MIN_LENGTH = 6


def _close_inside(word: str, name: str) -> bool:
    """True when some part of `name` is at most one edit away from `word`."""
    for size in (len(word) - 1, len(word), len(word) + 1):
        for start in range(0, len(name) - size + 1):
            if _one_edit_at_most(word, name[start:start + size]):
                return True
    return False


def _one_edit_at_most(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(long_)):
        if long_[:i] + long_[i + 1:] == short:
            return True
    return False


def build_update(activity: Activity, wod: Wod | None, class_name: str | None = None) -> Update | None:
    """The change to make, or None.

    A class with its own type (strength, mobility) gets its type and the class name as title, and
    no WOD: the day's WOD isn't what you did there. Only the footer is written, so it's done once.
    """
    if has_sync_marker(activity.description) or not is_untouched(activity):
        return None
    type_key = class_type(class_name)
    if type_key is not None:
        new_type = None if type_key == activity.type_key else type_key
        return Update(activity.activity_id, class_name.strip(), config.SYNC_FOOTER, new_type)
    if wod is None:
        return None
    return Update(activity.activity_id, wod.title, f"{wod.text}\n\n{config.SYNC_FOOTER}")


@dataclass(frozen=True)
class Box:
    """One CrossFit box: where its WOD comes from, and whether you booked a class there.

    `was_booked` answers True, False, or None for "can't tell". Adding a box = one more of these.
    """

    name: str
    get_wod: Callable[[date], Wod | None]
    was_booked: Callable[[date], bool | None]
    # The name of the class you booked there that day, or None when it isn't known.
    booked_class: Callable[[date], str | None] | None = None
    # The systems behind the WOD and the booking check, named in failure messages.
    wod_system: str = ""
    booking_system: str = ""
    # Why the booking check may answer "can't tell" without failing.
    cant_tell_reason: str = ""
    # The booking check can't answer for days before today. Such a day is skipped without failing:
    # the run on the day itself already reported it.
    no_past_answers: bool = False
    # Class names (config.loose form) that aren't WOD classes: a day you booked one is left alone.
    skip_classes: tuple[str, ...] = ()

    def skips(self, class_name: str | None) -> bool:
        name = config.loose(class_name or "")
        return bool(name) and any(word in name for word in self.skip_classes)

    @property
    def wods_from(self) -> str:
        return self.wod_system or self.name

    @property
    def bookings_from(self) -> str:
        return self.booking_system or self.name


# Used when no box says "booked". A placeholder for a future box that publishes WODs but has
# no booking schedule. Empty for now, so such days get nothing written.
DEFAULT_BOX: Box | None = None


_FAILED = "failed"


def _today() -> date:
    return datetime.now(config.TIMEZONE).date()


def _booked(box: Box, day: date, problems: P.Problems) -> bool | None | str:
    """True, False, None ("can't tell") or _FAILED. A failure is never read as "not booked"."""
    try:
        return box.was_booked(day)
    except Exception as exc:  # any failure, incl. auth: never guess from it
        logger.debug("%s: %s booking check failed (%s)", day, box.name, type(exc).__name__)
        problems.failed(box.bookings_from, "checking which class you booked", exc)
        return _FAILED


def _answer_words(box: Box, answer: bool | None | str) -> str:
    if answer is True:
        return f"{box.bookings_from}: booked"
    if answer is False:
        return f"{box.bookings_from}: not booked"
    if answer == _FAILED:
        return f"{box.bookings_from}: the check failed (see its own line)"
    reason = f" ({box.cant_tell_reason})" if box.cant_tell_reason else ""
    return f"{box.bookings_from}: can't tell{reason}"


def pick_box(day: date, boxes: Sequence[Box], problems: P.Problems | None = None) -> Box | None:
    """The box you trained at, or None when it isn't clear (nothing is written then).

    One box set up: it is used, no booking check. Otherwise: exactly one box says "booked"
    -> that box; two or more -> unclear; none, with some "can't tell" -> unclear; none at
    all -> the default box.
    """
    problems = problems if problems is not None else P.Problems()
    if len(boxes) == 1:
        return boxes[0]
    answers = [(box, _booked(box, day, problems)) for box in boxes]
    booked = [box for box, answer in answers if answer is True]
    if len(booked) == 1:
        logger.debug("%s: booked at %s", day, booked[0].name)
        return booked[0]
    found = ", ".join(_answer_words(box, answer) for box, answer in answers)
    if booked:
        problems.add("Booking check", "choosing the box",
                     f"Garmin has a HIIT, but a class was booked at more than one box ({found}). "
                     "Nothing was written for that day", day=day)
        return None
    if (day < _today() and not any(answer == _FAILED for _, answer in answers)
            and all(box.no_past_answers for box, answer in answers if answer is None)
            and any(answer is None for _, answer in answers)):
        logger.debug("%s: no booking found and the day is past what some box can answer; skipped", day)
        return None
    if any(answer is None or answer == _FAILED for _, answer in answers):
        logger.debug("%s: no booking found and some box can't tell; writing nothing", day)
        problems.add("Booking check", "finding the class you booked",
                     f"Garmin has a HIIT, but no booked class was found ({found}). "
                     "Nothing was written for that day", day=day)
        return None
    logger.debug("%s: booked nowhere -> default box (%s)", day, DEFAULT_BOX.name if DEFAULT_BOX else "none set")
    if DEFAULT_BOX is None:
        problems.add("Booking check", "finding the class you booked",
                     f"Garmin has a HIIT, but no booked class was found ({found}). "
                     "Nothing was written for that day", day=day)
    return DEFAULT_BOX


@dataclass(frozen=True)
class Resolved:
    box: Box | None
    wod: Wod | None
    class_name: str | None = None
    wod_failed: bool = False  # reading the WOD failed (recorded as a problem)
    skipped: bool = False  # a class that isn't a WOD class (Open Box): nothing is written


def _class_name(box: Box, day: date, problems: P.Problems) -> str | None:
    """A failed lookup means "name not known": the WOD is still written and the class stays HIIT."""
    if box.booked_class is None:
        return None
    try:
        name = box.booked_class(day)
    except Exception as exc:  # any failure, incl. auth: never guess from it
        problems.failed(box.bookings_from, "reading the name of the class you booked", exc)
        return None
    if not name:
        problems.add(box.bookings_from, "reading the name of the class you booked",
                     "a class was booked but its name wasn't found, so it stayed HIIT")
    return name


def resolve(day: date, boxes: Sequence[Box], problems: P.Problems | None = None) -> Resolved:
    problems = problems if problems is not None else P.Problems()
    box = pick_box(day, boxes, problems)
    if box is None:
        return Resolved(None, None)
    # The class name comes first: a strength or mobility class gets no WOD, so its WOD isn't read.
    # Its lookup problems count only when the name is used.
    name_problems = P.Problems()
    class_name = _class_name(box, day, name_problems)
    if box.skips(class_name):
        logger.debug("%s: booked a class that isn't a WOD class; left alone", day)
        return Resolved(box, None, class_name, skipped=True)
    if class_type(class_name) is not None:
        problems.extend(name_problems)
        return Resolved(box, None, class_name)
    try:
        wod = box.get_wod(day)
    except Exception as exc:  # recorded, and the next day still runs
        problems.failed(box.wods_from, "reading the WOD", exc)
        return Resolved(box, None, wod_failed=True)
    problems.extend(name_problems)
    return Resolved(box, with_day_note(day, wod), class_name)


def with_day_note(day: date, wod: Wod | None) -> Wod | None:
    """The WOD with the day's one-off note (config.DAY_NOTES) on top, or the note alone."""
    note = config.DAY_NOTES.get(day.isoformat())
    if not note:
        return wod
    section = Section(title="", body=note, workout_type="")
    if wod is None:
        return Wod(day, config.FALLBACK_TITLE, (section,))
    return replace(wod, sections=(section, *wod.sections))


class WodResolver:
    """Resolves each day's box and WOD at most once per run, shared by all destinations."""

    def __init__(self, boxes: Sequence[Box], problems: P.Problems | None = None) -> None:
        self._boxes = tuple(boxes)
        self._cache: dict[date, Resolved] = {}
        self.problems = problems if problems is not None else P.Problems()

    def get(self, day: date) -> Resolved:
        if day not in self._cache:
            self._cache[day] = resolve(day, self._boxes, self.problems)
        return self._cache[day]


def sync_day(day: date, garmin: Any, boxes: Sequence[Box], *, dry_run: bool,
             activities: tuple[Activity, ...] | None = None, wods: WodResolver | None = None) -> Outcome:
    if activities is None:
        activities = tuple(garmin.list_activities(day))
    activity, outcome = select_activity(activities)
    if activity is None:
        logger.debug("%s: %s", day, outcome.value)
        return outcome
    if has_sync_marker(activity.description) or not is_untouched(activity):
        logger.debug("%s: activity already synced or edited by hand", day)
        return Outcome.SKIPPED
    wods = wods if wods is not None else WodResolver(boxes)
    resolved = wods.get(day)
    if resolved.box is None:
        return Outcome.NO_BOX
    if resolved.skipped:
        return Outcome.SKIPPED_CLASS
    wod = resolved.wod
    if resolved.wod_failed:
        return Outcome.ERROR
    update = build_update(activity, wod, resolved.class_name)
    if update is None:  # no WOD, and a class that keeps HIIT
        logger.debug("%s: training found but no WOD available for that day", day)
        return Outcome.NO_WOD
    if dry_run:
        logger.debug("%s: would set title %r, a %d-char description and type %s", day, update.name,
                     len(update.description), update.type_key or "unchanged")
        return Outcome.WOULD_UPDATE
    try:
        if update.type_key:
            type_set = garmin.update_activity(update.activity_id, name=update.name,
                                              description=update.description, type_key=update.type_key)
        else:
            garmin.update_activity(update.activity_id, name=update.name, description=update.description)
            type_set = True
    except Exception as exc:
        wods.problems.failed(P.GARMIN, "writing the WOD into the activity", exc)
        return Outcome.ERROR
    if type_set is False:
        wods.problems.add(P.GARMIN, "changing the activity type",
                          f"Garmin has no activity type '{update.type_key}', so the WOD was written "
                          "and the type was left as HIIT")
    return Outcome.UPDATED


def sync_strava_day(day: date, activities: tuple[Activity, ...], strava: Any, wods: WodResolver, *,
                    dry_run: bool) -> StravaOutcome | None:
    """Write the day's WOD onto the Strava copy of the Garmin training activity.

    Returns None when Garmin shows no single training activity (nothing to mirror).
    """
    activity, _ = select_activity(activities)
    if activity is None:
        return None
    listed = _doing("reading the day's activities", strava.activities_on, day)
    match = find_match(listed, datetime.fromisoformat(activity.start_local))
    if match is None:
        logger.debug("%s: Strava doesn't have this activity yet", day)
        return StravaOutcome.NOT_FOUND
    if has_sync_marker(match.description) or not is_untouched_text(match.name, match.description):
        logger.debug("%s: Strava activity already synced or edited by hand", day)
        return StravaOutcome.SKIPPED
    resolved = wods.get(day)
    if resolved.skipped:
        return StravaOutcome.SKIPPED_CLASS
    wod = resolved.wod
    if wod is None and not class_type(resolved.class_name):
        return StravaOutcome.NO_WOD
    if dry_run:
        logger.debug("%s: would update the Strava activity too", day)
        return StravaOutcome.WOULD_UPDATE
    # Same title and text as on Garmin (a strength or mobility class gets no WOD). Strava's sport
    # type is left as it is.
    if class_type(resolved.class_name):
        title, text = resolved.class_name.strip(), config.SYNC_FOOTER
    else:
        title, text = wod.title, f"{wod.text}\n\n{config.SYNC_FOOTER}"
    _doing("writing the WOD into the activity", strava.update_activity, match, name=title, description=text)
    return StravaOutcome.UPDATED


class StepFailed(Exception):
    """A call to one system failed during a named part of the work."""

    def __init__(self, part: str, cause: Exception) -> None:
        super().__init__(part)
        self.part, self.cause = part, cause


def _doing(part: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        raise StepFailed(part, exc) from exc


def _strava_step(day: date, activities: tuple[Activity, ...], strava: Any, wods: WodResolver,
                 dry_run: bool) -> StravaOutcome | None:
    """Strava for one day, never raising: a Strava problem must not stop the Garmin sync."""
    try:
        return sync_strava_day(day, activities, strava, wods, dry_run=dry_run)
    except StepFailed as failed:
        wods.problems.failed(P.STRAVA, failed.part, failed.cause)
        if isinstance(failed.cause, StravaAuthError):
            return StravaOutcome.AUTH_FAILED
        return StravaOutcome.ERROR


def run_sync(end_day: date, *, days: int, garmin: Any, boxes: Sequence[Box], strava: Any = None,
             dry_run: bool, problems: P.Problems | None = None) -> Counter:
    """Process `days` days ending at `end_day` (inclusive), oldest first.

    Failures go into `problems` (one per system and part) and the next day still runs.
    """
    counts: Counter = Counter()
    wods = WodResolver(boxes, problems)
    for offset in range(days - 1, -1, -1):
        day = end_day - timedelta(days=offset)
        try:
            activities = tuple(garmin.list_activities(day))
        except Exception as exc:
            wods.problems.failed(P.GARMIN, "reading the day's activities", exc)
            counts[Outcome.ERROR] += 1
            continue
        outcome = sync_day(day, garmin, boxes, dry_run=dry_run, activities=activities, wods=wods)
        counts[outcome] += 1
        if outcome == Outcome.AMBIGUOUS:
            logger.warning("A day had two HIITs, so it was left unchanged.")
        if strava is not None:
            strava_outcome = _strava_step(day, activities, strava, wods, dry_run)
            if strava_outcome is not None:
                counts[strava_outcome] += 1
            if strava_outcome == StravaOutcome.AUTH_FAILED:
                strava = None  # don't keep hammering Strava with a dead login
    return counts
