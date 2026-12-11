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
- An activity already carrying the sync marker, or one the user renamed or described by hand,
  is never touched (idempotent, never overwrites manual edits).
- The day's WOD is resolved once and written to every destination (Garmin, and Strava when
  set up). Each destination applies the rules above on its own, so a day already done on
  Garmin can still be filled in on Strava, and a Strava problem never stops the Garmin sync.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Callable, Sequence

from arbox_sync import config
from arbox_sync.arbox_client import Wod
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
    WOULD_UPDATE = "would_update"
    UPDATED = "updated"


class StravaOutcome(str, Enum):
    NOT_FOUND = "strava_not_found"  # Strava hasn't received this activity yet; a later run catches it
    SKIPPED = "strava_skipped"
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
    lowered = (class_name or "").lower()
    for word, type_key in config.CLASS_NAME_TYPES:
        if word in lowered:
            return type_key
    return None


def build_update(activity: Activity, wod: Wod, class_name: str | None = None) -> Update | None:
    if has_sync_marker(activity.description) or not is_untouched(activity):
        return None
    description = f"{wod.text}\n\n{config.SYNC_FOOTER}"
    type_key = class_type(class_name)
    if type_key is None or type_key == activity.type_key:
        return Update(activity.activity_id, wod.title, description)
    return Update(activity.activity_id, class_name.strip(), description, type_key)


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


# Used when no box says "booked". A placeholder for a future box that publishes WODs but has
# no booking schedule. Empty for now, so such days get nothing written.
DEFAULT_BOX: Box | None = None


def _booked(box: Box, day: date) -> bool | None:
    """A failed check counts as "can't tell", never as "not booked"."""
    try:
        return box.was_booked(day)
    except Exception as exc:  # any failure, incl. auth: never guess from it
        logger.debug("%s: %s booking check failed (%s)", day, box.name, type(exc).__name__)
        return None


def pick_box(day: date, boxes: Sequence[Box]) -> Box | None:
    """The box you trained at, or None when it isn't clear (nothing is written then).

    One box set up: it is used, no booking check. Otherwise: exactly one box says "booked"
    -> that box; two or more -> unclear; none, with some "can't tell" -> unclear; none at
    all -> the default box.
    """
    if len(boxes) == 1:
        return boxes[0]
    answers = [(box, _booked(box, day)) for box in boxes]
    booked = [box for box, answer in answers if answer is True]
    if len(booked) == 1:
        logger.debug("%s: booked at %s", day, booked[0].name)
        return booked[0]
    if booked:
        logger.warning("A training day was booked at more than one box; left it unchanged.")
        return None
    if any(answer is None for _, answer in answers):
        logger.debug("%s: no booking found and some box can't tell; writing nothing", day)
        return None
    logger.debug("%s: booked nowhere -> default box (%s)", day, DEFAULT_BOX.name if DEFAULT_BOX else "none set")
    return DEFAULT_BOX


@dataclass(frozen=True)
class Resolved:
    box: Box | None
    wod: Wod | None
    class_name: str | None = None


def _class_name(box: Box, day: date) -> str | None:
    """A failed lookup means "name not known", so the class simply stays HIIT."""
    if box.booked_class is None:
        return None
    try:
        name = box.booked_class(day)
    except Exception as exc:  # any failure, incl. auth: never guess from it
        logger.warning("Couldn't read the booked class name at %s (%s); the class stays HIIT. "
                       "A login may have expired.", box.name, type(exc).__name__)
        return None
    if not name:
        logger.warning("No booked class name found at %s for a training day; the class stays HIIT.", box.name)
    return name


def resolve(day: date, boxes: Sequence[Box]) -> Resolved:
    box = pick_box(day, boxes)
    if box is None:
        return Resolved(None, None)
    wod = box.get_wod(day)
    return Resolved(box, wod, _class_name(box, day) if wod is not None else None)


class WodResolver:
    """Resolves each day's box and WOD at most once per run, shared by all destinations."""

    def __init__(self, boxes: Sequence[Box]) -> None:
        self._boxes = tuple(boxes)
        self._cache: dict[date, Resolved] = {}

    def get(self, day: date) -> Resolved:
        if day not in self._cache:
            self._cache[day] = resolve(day, self._boxes)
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
    resolved = wods.get(day) if wods is not None else resolve(day, boxes)
    if resolved.box is None:
        return Outcome.NO_BOX
    wod = resolved.wod
    if wod is None:
        logger.debug("%s: training found but no WOD available for that day", day)
        return Outcome.NO_WOD
    update = build_update(activity, wod, resolved.class_name)
    if dry_run:
        logger.debug("%s: would set title %r, a %d-char description and type %s", day, update.name,
                     len(update.description), update.type_key or "unchanged")
        return Outcome.WOULD_UPDATE
    if update.type_key:
        garmin.update_activity(update.activity_id, name=update.name, description=update.description,
                               type_key=update.type_key)
    else:
        garmin.update_activity(update.activity_id, name=update.name, description=update.description)
    return Outcome.UPDATED


def sync_strava_day(day: date, activities: tuple[Activity, ...], strava: Any, wods: WodResolver, *,
                    dry_run: bool) -> StravaOutcome | None:
    """Write the day's WOD onto the Strava copy of the Garmin training activity.

    Returns None when Garmin shows no single training activity (nothing to mirror).
    """
    activity, _ = select_activity(activities)
    if activity is None:
        return None
    match = find_match(strava.activities_on(day), datetime.fromisoformat(activity.start_local))
    if match is None:
        logger.debug("%s: Strava doesn't have this activity yet", day)
        return StravaOutcome.NOT_FOUND
    if has_sync_marker(match.description) or not is_untouched_text(match.name, match.description):
        logger.debug("%s: Strava activity already synced or edited by hand", day)
        return StravaOutcome.SKIPPED
    resolved = wods.get(day)
    wod = resolved.wod
    if wod is None:
        return StravaOutcome.NO_WOD
    if dry_run:
        logger.debug("%s: would update the Strava activity too", day)
        return StravaOutcome.WOULD_UPDATE
    # Same title as on Garmin. Strava's sport type is left as it is.
    title = resolved.class_name.strip() if class_type(resolved.class_name) else wod.title
    strava.update_activity(match, name=title, description=f"{wod.text}\n\n{config.SYNC_FOOTER}")
    return StravaOutcome.UPDATED


def _strava_step(day: date, activities: tuple[Activity, ...], strava: Any, wods: WodResolver,
                 dry_run: bool) -> StravaOutcome | None:
    """Strava for one day, never raising: a Strava problem must not stop the Garmin sync."""
    try:
        return sync_strava_day(day, activities, strava, wods, dry_run=dry_run)
    except StravaAuthError:
        logger.warning("Strava login expired or was rejected; skipping Strava for this run.")
        return StravaOutcome.AUTH_FAILED
    except RuntimeError as exc:
        logger.warning("%s: Strava request failed (%s); will retry next run.", day, exc)
        return StravaOutcome.ERROR


def run_sync(end_day: date, *, days: int, garmin: Any, boxes: Sequence[Box], strava: Any = None,
             dry_run: bool) -> Counter:
    """Process `days` days ending at `end_day` (inclusive), oldest first."""
    counts: Counter = Counter()
    wods = WodResolver(boxes)
    for offset in range(days - 1, -1, -1):
        day = end_day - timedelta(days=offset)
        activities = tuple(garmin.list_activities(day))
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
