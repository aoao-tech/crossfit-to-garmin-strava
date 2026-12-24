"""Central configuration. Every value can be overridden with an env var."""

import os
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo(os.getenv("SYNC_TIMEZONE", "Asia/Jerusalem"))

GARMIN_TOKEN_FILENAME = "garmin_tokens.json"
ARBOX_TOKEN_FILENAME = "arbox_token.txt"

ARBOX_API_BASE = os.getenv("ARBOX_API_BASE", "https://apiappv2.arboxapp.com")
ARBOX_APP_HEADERS = {"whitelabel": "Arbox", "version": "15", "referername": "app"}
HTTP_TIMEOUT_SECONDS = 20

# Which Arbox box/location counts as "my home box" when checking registration.
# These ids come from the member app's schedule/betweenDates request; override per box.
ARBOX_BOXES_ID = int(os.getenv("ARBOX_BOXES_ID", "23"))
ARBOX_LOCATIONS_BOX_ID = int(os.getenv("ARBOX_LOCATIONS_BOX_ID", "6"))

# Second WOD source: CrossFit Even Yehuda ("Box WOD" site, NextAuth session login).
# Used only on a day you booked a class there (checked with the Boostapp booking app).
CROSSFITEY_BASE = os.getenv("CROSSFITEY_BASE", "https://crossfitey.fit")
CROSSFITEY_TRACK = os.getenv("CROSSFITEY_TRACK", "CROSSFIT")
CROSSFITEY_SESSION_FILENAME = "crossfitey_session.json"

# Booking check for a box that takes bookings in a Boostapp app (Even Yehuda). The app has no
# history: it only answers for today onward, which is why the sync runs daily.
BOOSTAPP_BASE = os.getenv("BOOSTAPP_BASE", "https://app.boostapp.co.il")
BOOSTAPP_COOKIE_DOMAIN = "app.boostapp.co.il"
BOOSTAPP_SESSION_FILENAME = "boostapp_session.json"
# The app drops a day's classes around its last class (on Fridays by mid-afternoon), before the
# night's sync. So your registration is saved through the day (`boostapp save`) and the sync reads it
# from there. A registration seen once is kept, so an early "not registered" is fixed by a later save.
# A save before this hour (Israel time) is skipped: the day stays listed until its last class, so a
# morning registration is still there at noon.
BOOSTAPP_SAVE_FROM_HOUR = int(os.getenv("BOOSTAPP_SAVE_FROM_HOUR", "12"))
BOOSTAPP_BOOKINGS_FILENAME = "boostapp_bookings.json"
BOOSTAPP_BOOKINGS_KEEP_DAYS = 10  # longer than the sync's look-back

# Optional extra destination: Strava, through the same calls the strava.com website makes
# (the mobile API requires app attestation). Login is a browser session cookie.
STRAVA_BASE = os.getenv("STRAVA_BASE", "https://www.strava.com")
STRAVA_SESSION_FILENAME = "strava_session.json"
# The Strava "Remember me" login lasts 30 days. This many days before it expires, a run
# exits with an error on purpose, so GitHub emails you while Strava still works.
STRAVA_RENEW_WARN_DAYS = int(os.getenv("STRAVA_RENEW_WARN_DAYS", "3"))

FALLBACK_TITLE = os.getenv("SYNC_FALLBACK_TITLE", "CrossFit WOD")

# One-off notes for a day, written above that day's WOD. For a class whose workout the box only
# wrote on the board. Format: {"YYYY-MM-DD": "text"}. A day leaves the sync after 5 days.
DAY_NOTES = {
    "2026-12-13": ("Endurance: the metcon below once, with every rep count x4 "
                   "(3 wall walks become 12). For completion, not AMRAP, no rest. 20-minute time cap."),
}

# Garmin activity types that count as a CrossFit session. No such activity on a day = no training.
# Only HIIT: Cardio is kept for workouts outside the box, so the sync never touches it.
TRAINING_TYPE_KEYS = frozenset(
    k.strip() for k in os.getenv("SYNC_ACTIVITY_TYPES", "hiit").split(",") if k.strip()
)
# On a day with more than one training activity, the one of this type is the class.
CLASS_TYPE_KEY = "hiit"
# Endings of the names Garmin gives new activities of those types ("HIIT", "<City> HIIT", "Cardio"...).
DEFAULT_NAME_SUFFIXES = ("hiit", "cardio")


def loose(text: str) -> str:
    """A class name boiled down for matching: any case, any spacing or punctuation, English or Hebrew.

    "Core & Mobility", "CORE-MOBILITY" and "core mobility" all become "coremobility", and Hebrew
    vowel marks are dropped, so a word is found wherever and however a box writes it.
    """
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if ch.isalnum())


def _class_types(raw: str) -> tuple[tuple[str, str], ...]:
    pairs = []
    for item in raw.split(","):
        words, _, key = item.rpartition("=")
        for word in words.split("|"):
            if loose(word) and key.strip():
                pairs.append((loose(word), key.strip()))
    return tuple(pairs)


# The class you booked decides the Garmin activity type: a class whose name contains one of the
# words, anywhere and in any form, gets that type (you still record HIIT on the watch). Any other
# class stays HIIT, which is not a failure.
# Format: "word|word=garmin_type_key,word=garmin_type_key".
DEFAULT_CLASS_TYPES = ("strongman|סטרונגמן|strength|כוח|weightlifting|powerlifting|lifting|olympic|אולימפי|הרמת משקולות"
                       "=strength_training,"
                       "mobility|מוביליטי|ניידות|flexibility|גמישות|stretch|מתיח=mobility")
CLASS_NAME_TYPES = _class_types(os.getenv("SYNC_CLASS_TYPES", DEFAULT_CLASS_TYPES))
# Classes at Even Yehuda that have nothing to do with the WOD (Open Box): a day you booked one is left
# alone on Garmin and Strava, whatever the watch recorded. Matched like the words above, no typos.
DEFAULT_EY_SKIP_CLASSES = "open box|אופן בוקס|אופנבוקס"
EY_SKIP_CLASSES = tuple(w for w in (loose(x) for x in os.getenv("SYNC_EY_SKIP_CLASSES",
                                                                 DEFAULT_EY_SKIP_CLASSES).split("|")) if w)
# Every synced description ends with this footer. It is also how the sync knows an activity is
# done (never write twice). Older activities carry an older marker instead, still recognized.
PROJECT_URL = os.getenv("SYNC_PROJECT_URL", "https://github.com/aoao-tech/crossfit-to-garmin-strava")
SYNC_FOOTER = f"For more info: {PROJECT_URL}"
SYNC_MARKER = SYNC_FOOTER
LEGACY_SYNC_MARKERS = ("[wod-sync]", "[arbox-sync]")
# Runs are daily; 5 days back catches up days a run missed (Arbox days; a missed Even Yehuda
# day can't be checked any more, so it gets nothing written).
DEFAULT_LOOKBACK_DAYS = int(os.getenv("SYNC_LOOKBACK_DAYS", "5"))
# Days a booking problem was already emailed about. A lost day looks the same on every run, so it
# fails one run only. Kept a little longer than the look-back.
REPORTED_DAYS_FILENAME = "reported_days.json"
REPORTED_DAYS_KEEP = DEFAULT_LOOKBACK_DAYS + 5


def arbox_token_path() -> Path:
    """Where the Arbox token is cached locally. CI uses the ARBOX_TOKEN env var instead."""
    override = os.getenv("ARBOX_TOKEN_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / ARBOX_TOKEN_FILENAME


def garmin_token_path() -> Path:
    """Where Garmin session tokens live. Own folder (not ~/.garminconnect, which other tools use)."""
    override = os.getenv("GARMIN_TOKEN_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / GARMIN_TOKEN_FILENAME


def strava_session_path() -> Path:
    """Where the Strava website session cookie is cached. CI uses STRAVA_SESSION_PATH instead."""
    override = os.getenv("STRAVA_SESSION_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / STRAVA_SESSION_FILENAME


def crossfitey_session_path() -> Path:
    """Where the CrossFitEY NextAuth session cookie is cached. CI uses CROSSFITEY_SESSION instead."""
    override = os.getenv("CROSSFITEY_SESSION_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / CROSSFITEY_SESSION_FILENAME


def boostapp_bookings_path() -> Path:
    """Where saved registrations are kept. CI uses BOOSTAPP_BOOKINGS_PATH."""
    override = os.getenv("BOOSTAPP_BOOKINGS_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / BOOSTAPP_BOOKINGS_FILENAME


def reported_days_path() -> Path:
    """Where the days already emailed about are kept. CI uses REPORTED_DAYS_PATH."""
    override = os.getenv("REPORTED_DAYS_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / REPORTED_DAYS_FILENAME


def boostapp_session_path() -> Path:
    """Where the Boostapp login cookie and box code are cached. CI uses BOOSTAPP_SESSION_PATH."""
    override = os.getenv("BOOSTAPP_SESSION_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".garmin-to-arbox" / BOOSTAPP_SESSION_FILENAME
