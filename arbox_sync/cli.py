"""Command line entry point: `python -m arbox_sync ...`."""

from __future__ import annotations

import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone

import click

from arbox_sync import boostapp_client as boostapp_mod
from arbox_sync import config
from arbox_sync import problems as P
from arbox_sync import strava_client as strava_mod
from arbox_sync.arbox_client import ArboxAuthError, ArboxClient, load_token, save_token
from arbox_sync.crossfitey_client import (
    CrossFitEyAuthError,
    CrossFitEyClient,
    load_session,
    save_session,
)
from arbox_sync.crossfitey_client import login as crossfitey_do_login
from arbox_sync.garmin_client import GarminAuthError, GarminClient, interactive_login
from arbox_sync.sync import Box, Outcome, StravaOutcome, run_sync

EXIT_AUTH = 2  # a login was rejected, expired or isn't saved
EXIT_RENEW = 3  # everything worked, but a login needs renewing soon (so GitHub emails you)
# Something else failed: a request, a HIIT day with no booked class found, a missing class name.
# Each failure is printed as its own line naming the system and the part that failed.
EXIT_PROBLEM = 4
EXIT_NO_CLASS = EXIT_PROBLEM


def _fail_line(line: str, system: str) -> None:
    """One failure, on stderr and (in GitHub Actions) as an error line GitHub puts in its email."""
    click.echo(f"FAILED: {line}", err=True)
    if P.in_github_actions():
        click.echo(f"::error title={P._escape(system, prop=True)}::{P._escape(line)}")


def _fail_now(system: str, part: str, exc: Exception) -> None:
    what, _ = P.describe(exc)
    _fail_line(P.Problem(system, part, what).line(), system)
    sys.exit(EXIT_AUTH)


def _today() -> date:
    return datetime.now(config.TIMEZONE).date()


def _parse_date(_ctx, _param, value: str | None) -> date:
    if value is None:
        return _today()
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise click.BadParameter("use YYYY-MM-DD") from None


def _garmin() -> GarminClient:
    try:
        return GarminClient.from_tokens(config.garmin_token_path())
    except GarminAuthError as exc:
        _fail_now(P.GARMIN, "logging in", exc)


@click.group()
@click.option("-v", "--verbose", is_flag=True, help="Debug logging for this tool (local use only).")
def main(verbose: bool) -> None:
    # Keep third-party libraries (Garmin HTTP layer, urllib3) at WARNING so they never
    # print tokens, even with -v. Only this package's own logs go to DEBUG.
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("arbox_sync").setLevel(logging.DEBUG if verbose else logging.WARNING)


def _arbox() -> ArboxClient:
    try:
        return ArboxClient(load_token())
    except ArboxAuthError as exc:
        _fail_now(P.ARBOX, "logging in", exc)


def _crossfitey() -> CrossFitEyClient | None:
    """Build the second WOD source if a session is configured, else None (Arbox-only)."""
    try:
        return CrossFitEyClient(load_session())
    except CrossFitEyAuthError:
        return None


def _boostapp() -> boostapp_mod.BoostappClient | None:
    """The Boostapp booking check (Even Yehuda) if a login is configured, else None."""
    try:
        return boostapp_mod.BoostappClient(boostapp_mod.load_session(), saved=boostapp_mod.load_bookings())
    except boostapp_mod.BoostappAuthError:
        return None


def _no_booking_check(_day: date) -> None:
    """The second box with no Boostapp login: its bookings can't be checked, which is a failure."""
    raise boostapp_mod.BoostappAuthError(f"No Boostapp login is saved. {boostapp_mod.RELOGIN_HINT}")


def _boxes(arbox_client, crossfitey_client, boostapp_client) -> tuple[Box, ...]:
    """The boxes you train at. To add a box: its WOD reader + booking check, one entry here."""
    boxes = [Box("arbox", arbox_client.get_wod, arbox_client.is_registered, arbox_client.booked_class,
                 wod_system=P.ARBOX, booking_system=P.ARBOX)]
    if crossfitey_client is not None:
        booked = boostapp_client.was_booked if boostapp_client is not None else _no_booking_check
        booked_class = boostapp_client.booked_class if boostapp_client is not None else None
        why = "the app no longer lists that day and no registration was saved for it"
        boxes.append(Box("even_yehuda", crossfitey_client.get_wod, booked, booked_class,
                         wod_system=P.EY_WORKOUTS, booking_system=P.EY_REGISTRATION, cant_tell_reason=why,
                         no_past_answers=True, skip_classes=config.EY_SKIP_CLASSES))
    return tuple(boxes)


def _strava() -> strava_mod.StravaClient | None:
    """Strava as an extra destination if a session is configured, else None (Garmin only)."""
    try:
        return strava_mod.StravaClient(strava_mod.load_session())
    except strava_mod.StravaAuthError:
        return None


def _strava_followup(client: strava_mod.StravaClient | None, counts) -> int:
    """Save a login Strava renewed; return a non-zero exit code when you need to act.

    A failed Strava login is already one of the run's problem lines; this only sets the exit code.
    """
    if client is None:
        return 0
    if client.session_changed():
        strava_mod.save_session(client.current_cookies())
        click.echo("Strava renewed the login; saved.")
    if counts[StravaOutcome.AUTH_FAILED]:
        return EXIT_AUTH
    expiry = strava_mod.session_expiry(client.current_cookies())
    if strava_mod.renewal_due(expiry, datetime.now(timezone.utc), config.STRAVA_RENEW_WARN_DAYS):
        line = (f"Strava: the login expires on {expiry:%Y-%m-%d}. Strava still works for now. "
                f"{strava_mod.RELOGIN_HINT}")
        click.echo(f"ACTION NEEDED: {line}", err=True)
        if P.in_github_actions():
            click.echo(f"::error title=Strava::{P._escape(line)}")
        return EXIT_RENEW
    return 0


def _load_reported() -> set[date]:
    try:
        raw = json.loads(config.reported_days_path().read_text(encoding="utf-8"))
        return {date.fromisoformat(d) for d in raw}
    except (OSError, ValueError, TypeError):
        return set()


def _save_reported(days: set[date], today: date) -> None:
    keep = sorted(d for d in days if d >= today - timedelta(days=config.REPORTED_DAYS_KEEP))
    path = config.reported_days_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([d.isoformat() for d in keep]), encoding="utf-8")


@main.command()
@click.option("--date", "day", callback=_parse_date, help="Last day to process, default today (Asia/Jerusalem).")
@click.option("--backfill", "days", default=config.DEFAULT_LOOKBACK_DAYS, show_default=True,
              help="How many days to process, ending at --date.")
@click.option("--apply", is_flag=True, help="Actually write to Garmin (and Strava). Without it, nothing changes.")
def sync(day: date, days: int, apply: bool) -> None:
    """Write each day's WOD into that day's Garmin (and Strava) HIIT activity."""
    garmin_client, arbox_client = _garmin(), _arbox()
    crossfitey_client, boostapp_client, strava_client = _crossfitey(), _boostapp(), _strava()
    boxes = _boxes(arbox_client, crossfitey_client, boostapp_client)
    problems = P.Problems()
    try:
        counts = run_sync(day, days=days, garmin=garmin_client, boxes=boxes, strava=strava_client,
                          dry_run=not apply, problems=problems)
    except (ArboxAuthError, GarminAuthError) as exc:
        _fail_now(P.ARBOX if isinstance(exc, ArboxAuthError) else P.GARMIN, "syncing", exc)
    if crossfitey_client is not None and crossfitey_client.session_changed():
        path = save_session(crossfitey_client.current_cookies())
        click.echo(f"CrossFitEY session refreshed, saved to {path}")
    summary = " ".join(f"{o.value}={counts[o]}" for o in (*Outcome, *StravaOutcome) if counts[o])
    click.echo(f"{'' if apply else 'DRY RUN (use --apply to write): '}{days} days: {summary}")
    if counts[Outcome.AMBIGUOUS]:
        click.echo("WARNING: some days had two HIITs and were left unchanged.", err=True)
    code = _strava_followup(strava_client, counts)
    if apply:
        # A lost day looks the same on every run: email it once, then just count it.
        reported = _load_reported()
        problems, left_out = problems.without_reported(reported)
        if left_out:
            click.echo(f"{left_out} problem(s) already reported by an earlier run, not failing again.")
        if problems.days() - reported:
            _save_reported(reported | problems.days(), _today())
    if problems:
        click.echo(f"FAILED: {len(problems)} problem(s), in {', '.join(problems.systems())}:", err=True)
        for problem, times in problems.items():
            _fail_line(problem.line(times), problem.system)
        code = code or (EXIT_AUTH if problems.login else EXIT_PROBLEM)
    if code:
        sys.exit(code)


@main.group()
def arbox() -> None:
    """Arbox commands."""


@arbox.command(name="login")
def arbox_login() -> None:
    """One-time login. Saves the token only, never the password."""
    email = click.prompt("Arbox email")
    password = click.prompt("Arbox password", hide_input=True)
    try:
        token = ArboxClient.login(email, password)
    except ArboxAuthError as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    path = save_token(token, config.arbox_token_path())
    click.echo(f"Logged in. Token saved to {path}")


@arbox.command()
@click.option("--date", "day", callback=_parse_date, help="YYYY-MM-DD, default today (Asia/Jerusalem).")
def wod(day: date) -> None:
    """Print the WOD for a date as JSON ({} when there is none)."""
    client = _arbox()
    try:
        result = client.get_wod(day)
    except ArboxAuthError as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    payload = {"date": day.isoformat(), "title": result.title, "text": result.text} if result else {}
    click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@main.group()
def crossfitey() -> None:
    """CrossFit Even Yehuda commands (second WOD source)."""


@crossfitey.command(name="login")
def crossfitey_login() -> None:
    """One-time login. Saves the session cookie only, never the password."""
    email = click.prompt("CrossFitEY email")
    password = click.prompt("CrossFitEY password", hide_input=True)
    try:
        cookies = crossfitey_do_login(email, password)
    except CrossFitEyAuthError as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    path = save_session(cookies)
    click.echo(f"Logged in. Session saved to {path}")


@crossfitey.command(name="wod")
@click.option("--date", "day", callback=_parse_date, help="YYYY-MM-DD, default today (Asia/Jerusalem).")
def crossfitey_wod(day: date) -> None:
    """Print the CrossFitEY WOD for a date as JSON ({} when there is none)."""
    client = _crossfitey()
    if client is None:
        click.echo("ERROR: no CrossFitEY session. Run `crossfitey login` first.", err=True)
        sys.exit(EXIT_AUTH)
    try:
        result = client.get_wod(day)
    except CrossFitEyAuthError as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    payload = {"date": day.isoformat(), "title": result.title, "text": result.text} if result else {}
    click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@main.group()
def boostapp() -> None:
    """Boostapp booking check (the box whose bookings are in a Boostapp app)."""


@boostapp.command(name="login")
def boostapp_login() -> None:
    """Setup, about once a year: save the app's login cookie and the box code.

    Log in to the box's app (SMS code), then read its `login_...` cookie and the box code
    (`GetUrl=` in the app's Home.php address) from the app's traffic. Only that cookie is kept.
    """
    raw = click.prompt("Boostapp login cookie or Cookie header (hidden)", hide_input=True)
    cookie = boostapp_mod.login_cookie(raw)
    if cookie is None:
        click.echo("ERROR: no `login_...` cookie in that text. Log in to the app again and copy it.", err=True)
        sys.exit(EXIT_AUTH)
    session = {"cookie": cookie, "box": click.prompt("Box code (the GetUrl= value)").strip()}
    try:
        boostapp_mod.BoostappClient(session).classes(_today())
    except (boostapp_mod.BoostappAuthError, RuntimeError) as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    path = boostapp_mod.save_session(session)
    click.echo(f"Logged in. Saved to {path}. Put its contents in the BOOSTAPP_SESSION secret.")


@boostapp.command(name="booked")
@click.option("--date", "day", callback=_parse_date, help="YYYY-MM-DD, default today (Asia/Jerusalem).")
def boostapp_booked(day: date) -> None:
    """Did you book a class that day? Prints true, false, or null (can't tell: past days)."""
    client = _boostapp()
    if client is None:
        click.echo("ERROR: no Boostapp login. Run `boostapp login` first.", err=True)
        sys.exit(EXIT_AUTH)
    try:
        answer = client.was_booked(day)
    except (boostapp_mod.BoostappAuthError, RuntimeError) as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    click.echo(json.dumps({"date": day.isoformat(), "booked": answer}))


@boostapp.command(name="save")
def boostapp_save() -> None:
    """Save today's registration, so the night's sync still finds it after the app drops the day.

    Run from noon to evening (from BOOSTAPP_SAVE_FROM_HOUR, 12:00). A registration seen once is kept.
    Prints no class names and no booking details.
    """
    now = datetime.now(config.TIMEZONE)
    if now.hour < config.BOOSTAPP_SAVE_FROM_HOUR:
        click.echo(f"Too early to save ({now:%H:%M}, saves start at {config.BOOSTAPP_SAVE_FROM_HOUR}:00). Nothing saved.")
        return
    try:
        client = boostapp_mod.BoostappClient(boostapp_mod.load_session())
        classes = client.classes(now.date())
    except boostapp_mod.BoostappAuthError as exc:
        _fail_now(P.EY_REGISTRATION, "saving today's registration", exc)
    except RuntimeError as exc:
        what, _ = P.describe(exc)
        _fail_line(P.Problem(P.EY_REGISTRATION, "saving today's registration", what).line(), P.EY_REGISTRATION)
        sys.exit(EXIT_PROBLEM)
    saved = boostapp_mod.load_bookings()
    updated = boostapp_mod.record_day(saved, classes, now.date())
    if boostapp_mod.day_answer(classes, now.date()) is None:
        click.echo("The app lists no classes today, so there was nothing to save.")
    elif saved.get(now.date().isoformat()) == updated.get(now.date().isoformat()):
        click.echo("Today's registration was already saved.")
    else:
        click.echo("Saved today's registration.")
    if updated != saved:
        boostapp_mod.save_bookings(updated)


@main.group()
def strava() -> None:
    """Strava commands (optional extra destination)."""


@strava.command(name="login")
def strava_login() -> None:
    """Setup, about once a month: paste your browser's Cookie header for strava.com.

    Only the "Remember me" cookies are kept (never a password), and they last 30 days.
    """
    click.echo("Log in at strava.com with your email and 'Remember me' ticked, then copy the Cookie header.")
    raw = click.prompt("Strava Cookie header (hidden)", hide_input=True)
    cookies = strava_mod.remember_cookies(strava_mod.parse_cookie_header(raw))
    if not cookies:
        click.echo("ERROR: no 'Remember me' cookies in that header. Log in with 'Remember me' ticked "
                   "and copy the Cookie header again.", err=True)
        sys.exit(EXIT_AUTH)
    try:
        strava_mod.StravaClient(cookies).check()
    except (strava_mod.StravaAuthError, RuntimeError) as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    path = strava_mod.save_session(cookies)
    expiry = strava_mod.session_expiry(cookies)
    until = f" Valid until {expiry:%Y-%m-%d}." if expiry else ""
    click.echo(f"Logged in. Session saved to {path}.{until}")


@strava.command(name="activities")
@click.option("--date", "day", callback=_parse_date, help="YYYY-MM-DD, default today (Asia/Jerusalem).")
def strava_activities(day: date) -> None:
    """List your Strava activities on a date as JSON (local use: shows names)."""
    client = _strava()
    if client is None:
        click.echo("ERROR: no Strava session. Run `strava login` first.", err=True)
        sys.exit(EXIT_AUTH)
    try:
        acts = client.activities_on(day)
    except (strava_mod.StravaAuthError, RuntimeError) as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(EXIT_AUTH)
    rows = [{"activity_id": a.activity_id, "name": a.name, "start_local": a.start_local.isoformat(sep=" "),
             "has_description": bool(a.description)} for a in acts]
    click.echo(json.dumps(rows, ensure_ascii=False, indent=2))


@main.group()
def garmin() -> None:
    """Garmin Connect commands."""


@garmin.command()
def login() -> None:
    """One-time interactive login. Saves tokens only, never the password."""
    email = click.prompt("Garmin email")
    password = click.prompt("Garmin password", hide_input=True)
    path = config.garmin_token_path()
    try:
        needed_mfa = interactive_login(email, password, path, ask_code=lambda: click.prompt("Garmin MFA code"))
    except Exception as exc:  # never echo library messages, they may hold secrets
        click.echo(f"ERROR: Garmin login failed ({type(exc).__name__}). Check email/password and try again.", err=True)
        sys.exit(EXIT_AUTH)
    click.echo(f"Logged in{' (MFA was required)' if needed_mfa else ' (no MFA)'}. Tokens saved to {path}")


@garmin.command()
@click.option("--date", "day", callback=_parse_date, help="YYYY-MM-DD, default today (Asia/Jerusalem).")
def activities(day: date) -> None:
    """List activities on a local date as JSON (local use: shows names)."""
    rows = [
        {
            "activity_id": a.activity_id,
            "name": a.name,
            "type_key": a.type_key,
            "start_local": a.start_local,
            "has_description": bool(a.description),
        }
        for a in _garmin().list_activities(day)
    ]
    click.echo(json.dumps(rows, ensure_ascii=False, indent=2))


@garmin.command()
@click.option("--filter", "text", default="", help="Substring of the type key, e.g. hiit or strength.")
def types(text: str) -> None:
    """List Garmin activity types (typeId, typeKey, parentTypeId)."""
    wanted = [
        {"typeId": t.get("typeId"), "typeKey": t.get("typeKey"), "parentTypeId": t.get("parentTypeId")}
        for t in _garmin().activity_types()
        if text.lower() in str(t.get("typeKey", "")).lower()
    ]
    click.echo(json.dumps(wanted, indent=2))


@garmin.command()
@click.option("--days", default=7, show_default=True, help="How many days back to count.")
@click.option("--date", "day", callback=_parse_date, help="Last day of the window, default today.")
def check(days: int, day: date) -> None:
    """Read-only health check. Prints counts only (safe for public CI logs)."""
    client = _garmin()
    total = sum(len(client.list_activities(day - timedelta(days=i))) for i in range(days))
    click.echo(f"Garmin OK: {total} activities in the last {days} days.")
