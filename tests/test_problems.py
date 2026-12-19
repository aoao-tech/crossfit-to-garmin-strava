"""Every failure names its system (Garmin, Arbox, Even Yehuda workouts or registration, Strava)
and the part that failed, and the rest of the run still happens."""

from datetime import date, datetime

from arbox_sync import problems as P
from arbox_sync import sync as sync_mod
from arbox_sync.arbox_client import ArboxAuthError, Section, Wod
from arbox_sync.garmin_client import Activity
from arbox_sync.strava_client import StravaActivity, StravaAuthError
from arbox_sync.sync import Box, Outcome, StravaOutcome, run_sync

DAY = date(2026, 12, 11)
WOD = Wod(DAY, "CrossFit WOD", (Section("Metcon", "5 ATLAS STONES", "General"),))


def hiit():
    return Activity(1, "HIIT", "", "hiit", "2026-12-11 18:00:00")


class LibraryError(Exception):
    """Stands in for an error from a library: its message may hold a secret."""


class FakeGarmin:
    def __init__(self, acts=(), list_raises=None, update_raises=None, type_set=True):
        self.acts, self.list_raises, self.update_raises, self.type_set = acts, list_raises, update_raises, type_set
        self.updates = []

    def list_activities(self, day):
        if self.list_raises:
            raise self.list_raises
        return self.acts

    def update_activity(self, activity_id, *, name, description, type_key=None):
        if self.update_raises:
            raise self.update_raises
        self.updates.append(activity_id)
        return self.type_set


def call(answer):
    def fn(_day):
        if isinstance(answer, Exception):
            raise answer
        return answer
    return fn


def arbox(wod=WOD, booked=True, name="CrossFit"):
    return Box("arbox", call(wod), call(booked), call(name), wod_system=P.ARBOX, booking_system=P.ARBOX)


def even_yehuda(wod=WOD, booked=None, name=None, no_past_answers=False):
    return Box("even_yehuda", call(wod), call(booked), call(name), wod_system=P.EY_WORKOUTS,
               booking_system=P.EY_REGISTRATION, cant_tell_reason="the app only answers for today and later",
               no_past_answers=no_past_answers)


def run(garmin, boxes, days=1, strava=None):
    problems = P.Problems()
    counts = run_sync(DAY, days=days, garmin=garmin, boxes=boxes, strava=strava, dry_run=False,
                      problems=problems)
    return counts, problems


def test_a_clean_run_has_no_problems():
    counts, problems = run(FakeGarmin((hiit(),)), (arbox(),))
    assert counts[Outcome.UPDATED] == 1 and not problems


def test_arbox_wod_login_failure_names_arbox_and_the_wod():
    expired = ArboxAuthError("Arbox rejected the saved token (HTTP 401).")
    counts, problems = run(FakeGarmin((hiit(),)), (arbox(wod=expired),))
    assert counts[Outcome.ERROR] == 1
    assert problems.lines() == ["Arbox: reading the WOD failed: Arbox rejected the saved token (HTTP 401)."]
    assert problems.login


def test_even_yehuda_workouts_and_registration_are_told_apart():
    site_down = RuntimeError("CrossFitEY /week failed with HTTP 502")
    _, problems = run(FakeGarmin((hiit(),)), (arbox(booked=False), even_yehuda(wod=site_down, booked=True)))
    assert problems.lines() == [
        "Even Yehuda workouts (the CrossFitEY WOD site): reading the WOD failed: CrossFitEY /week failed with HTTP 502"]


def test_a_failed_registration_check_names_the_booking_app():
    app_down = RuntimeError("Boostapp classes failed with HTTP 500")
    _, problems = run(FakeGarmin((hiit(),)), (arbox(booked=False), even_yehuda(booked=app_down)))
    assert problems.lines() == [
        "Even Yehuda registration (the Boostapp booking app): checking which class you booked failed: "
        "Boostapp classes failed with HTTP 500",
        "Booking check: finding the class you booked failed: Garmin has a HIIT, but no booked class was found "
        "(Arbox: not booked, Even Yehuda registration (the Boostapp booking app): the check failed (see its "
        "own line)). Nothing was written for that day",
    ]


def test_no_class_found_says_what_each_box_answered():
    counts, problems = run(FakeGarmin((hiit(),)), (arbox(booked=False), even_yehuda(booked=None)))
    assert counts[Outcome.NO_BOX] == 1
    assert problems.lines() == [
        "Booking check: finding the class you booked failed: Garmin has a HIIT, but no booked class was found "
        "(Arbox: not booked, Even Yehuda registration (the Boostapp booking app): can't tell (the app only "
        "answers for today and later)). Nothing was written for that day"]


def test_a_past_day_the_app_cant_answer_for_is_skipped_without_failing(monkeypatch):
    monkeypatch.setattr(sync_mod, "_today", lambda: date(2026, 12, 12))
    counts, problems = run(FakeGarmin((hiit(),)), (arbox(booked=False), even_yehuda(no_past_answers=True)))
    assert counts[Outcome.NO_BOX] == 1
    assert problems.lines() == []


def test_the_same_day_still_fails_on_the_day_itself(monkeypatch):
    monkeypatch.setattr(sync_mod, "_today", lambda: DAY)
    counts, problems = run(FakeGarmin((hiit(),)), (arbox(booked=False), even_yehuda(no_past_answers=True)))
    assert counts[Outcome.NO_BOX] == 1
    assert len(problems.lines()) == 1 and problems.lines()[0].startswith("Booking check:")


def test_a_past_day_still_fails_when_a_booking_check_failed(monkeypatch):
    monkeypatch.setattr(sync_mod, "_today", lambda: date(2026, 12, 12))
    counts, problems = run(FakeGarmin((hiit(),)),
                           (arbox(booked=False), even_yehuda(booked=RuntimeError("down"), no_past_answers=True)))
    assert any(line.startswith("Booking check:") for line in problems.lines())


def test_a_missing_class_name_is_reported_and_the_wod_still_written():
    garmin = FakeGarmin((hiit(),))
    counts, problems = run(garmin, (arbox(name=None),))
    assert counts[Outcome.UPDATED] == 1 and garmin.updates == [1]
    assert problems.lines() == ["Arbox: reading the name of the class you booked failed: a class was booked "
                                "but its name wasn't found, so it stayed HIIT"]


def test_garmin_read_failure_hides_the_library_message_and_next_days_run():
    garmin = FakeGarmin(list_raises=LibraryError("token=abc123"))
    counts, problems = run(garmin, (arbox(),), days=3)
    assert counts[Outcome.ERROR] == 3
    assert problems.lines() == ["Garmin: reading the day's activities failed: unexpected error (LibraryError) "
                                "(3 times this run)"]
    assert "abc123" not in " ".join(problems.lines())


def test_garmin_write_failure_names_garmin():
    counts, problems = run(FakeGarmin((hiit(),), update_raises=LibraryError("x")), (arbox(),))
    assert counts[Outcome.ERROR] == 1
    assert problems.lines() == ["Garmin: writing the WOD into the activity failed: unexpected error (LibraryError)"]


def test_garmin_without_the_type_is_reported():
    _, problems = run(FakeGarmin((hiit(),), type_set=False), (arbox(name="Core Mobility"),))
    assert problems.lines() == ["Garmin: changing the activity type failed: Garmin has no activity type "
                                "'mobility', so the WOD was written and the type was left as HIIT"]


class FakeStrava:
    def __init__(self, list_raises=None, update_raises=None):
        self.list_raises, self.update_raises = list_raises, update_raises

    def activities_on(self, day):
        if self.list_raises:
            raise self.list_raises
        return (StravaActivity(9, "Evening HIIT", "", datetime(2026, 12, 11, 18, 0, 1), {}),)

    def update_activity(self, act, *, name, description):
        if self.update_raises:
            raise self.update_raises


def test_strava_read_and_write_are_told_apart():
    _, problems = run(FakeGarmin((hiit(),)), (arbox(),),
                      strava=FakeStrava(list_raises=RuntimeError("Strava activity list failed (HTTP 500)")))
    assert problems.lines() == ["Strava: reading the day's activities failed: Strava activity list failed (HTTP 500)"]
    counts, problems = run(FakeGarmin((hiit(),)), (arbox(),),
                           strava=FakeStrava(update_raises=StravaAuthError("Strava session expired or rejected.")))
    assert counts[StravaOutcome.AUTH_FAILED] == 1 and counts[Outcome.UPDATED] == 1
    assert problems.lines() == ["Strava: writing the WOD into the activity failed: Strava session expired or rejected."]
    assert problems.login


def test_github_error_line_escapes_newlines_and_title_colons():
    assert P._escape("a\nb%c") == "a%0Ab%25c"
    assert P._escape("x: y, z", prop=True) == "x%3A y%2C z"


def test_a_failed_booking_check_fails_the_run_even_when_the_other_box_answers():
    garmin = FakeGarmin((hiit(),))
    counts, problems = run(garmin, (arbox(booked=RuntimeError("Arbox request failed with HTTP 500")),
                                    even_yehuda(booked=True, name="CrossFit")))
    assert counts[Outcome.UPDATED] == 1  # Even Yehuda said yes, so its WOD is still written
    assert problems.lines() == ["Arbox: checking which class you booked failed: Arbox request failed with HTTP 500"]


def test_no_booking_check_happens_on_a_day_without_hiit():
    rest_day = FakeGarmin((Activity(1, "Run", "", "running", "2026-12-11 07:00:00"),))
    _, problems = run(rest_day, (arbox(booked=RuntimeError("down")), even_yehuda(booked=RuntimeError("down"))))
    assert not problems


def test_a_lost_day_is_tied_to_its_day():
    _, problems = run(FakeGarmin((hiit(),)), (arbox(booked=False), even_yehuda(booked=None)))
    assert problems.days() == {DAY}


def test_a_problem_already_reported_for_every_day_is_left_out():
    problems = P.Problems()
    problems.add("Booking check", "finding the class you booked", "x", day=date(2026, 12, 16))
    problems.add(P.GARMIN, "logging in", "expired", login=True)
    kept, left_out = problems.without_reported({date(2026, 12, 16)})
    assert left_out == 1
    assert kept.lines() == ["Garmin: logging in failed: expired"]


def test_a_new_day_with_the_same_problem_is_still_reported():
    problems = P.Problems()
    problems.add("Booking check", "finding the class you booked", "x", day=date(2026, 12, 16))
    problems.add("Booking check", "finding the class you booked", "x", day=date(2026, 12, 18))
    kept, left_out = problems.without_reported({date(2026, 12, 16)})
    assert left_out == 0 and kept.days() == {date(2026, 12, 16), date(2026, 12, 18)}
