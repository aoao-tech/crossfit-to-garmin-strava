"""An Open Box class at Even Yehuda isn't a WOD class: that day is left alone on Garmin and Strava."""

from collections import Counter
from datetime import date, datetime

from arbox_sync import config
from arbox_sync import problems as P
from arbox_sync.arbox_client import Section, Wod
from arbox_sync.garmin_client import Activity
from arbox_sync.strava_client import StravaActivity
from arbox_sync.sync import Box, Outcome, StravaOutcome, run_sync

DAY = date(2026, 12, 24)
WOD = Wod(DAY, "CrossFit WOD", (Section("Metcon", "21-15-9 THRUSTERS", "For time"),))


class FakeGarmin:
    def __init__(self):
        self.updates = []

    def list_activities(self, day):
        return (Activity(1, "HIIT", "", "hiit", "2026-12-24 07:00:00"),) if day == DAY else ()

    def update_activity(self, activity_id, *, name, description, type_key=None):
        self.updates.append((activity_id, name, type_key))


class FakeStrava:
    def __init__(self):
        self.updates = []

    def activities_on(self, day):
        return [StravaActivity("99", "Morning HIIT", "", datetime(2026, 12, 24, 7, 0, 0), raw={})]

    def update_activity(self, act, *, name, description):
        self.updates.append((act.activity_id, name, description))


class Counted:
    def __init__(self, value):
        self.value, self.calls = value, 0

    def __call__(self, _day):
        self.calls += 1
        return self.value


def even_yehuda(class_name, wod=None):
    """Arbox not booked, Even Yehuda booked `class_name`, as the real run sets the boxes up."""
    arbox = Box("arbox", lambda _day: WOD, lambda _day: False, lambda _day: None)
    ey = Box("even_yehuda", wod or Counted(WOD), lambda _day: True, lambda _day: class_name,
             skip_classes=config.EY_SKIP_CLASSES)
    return (arbox, ey)


def run(boxes):
    garmin, strava, problems = FakeGarmin(), FakeStrava(), P.Problems()
    counts = run_sync(DAY, days=1, garmin=garmin, boxes=boxes, strava=strava, dry_run=False,
                      problems=problems)
    return counts, garmin, strava, problems


def test_open_box_day_writes_nothing_anywhere_and_never_fails():
    wod = Counted(WOD)
    counts, garmin, strava, problems = run(even_yehuda("Open Box", wod))
    assert garmin.updates == [] and strava.updates == []
    assert counts == Counter({Outcome.SKIPPED_CLASS: 1, StravaOutcome.SKIPPED_CLASS: 1})
    assert not problems
    assert wod.calls == 0  # the metcon isn't even read


def test_open_box_is_found_however_the_app_writes_it():
    for name in ("OPEN BOX", "open box", "OpenBox", "Open-Box", "Open Box 06:30", "אופן בוקס"):
        counts, garmin, strava, _ = run(even_yehuda(name))
        assert garmin.updates == [] and strava.updates == [], name
        assert counts[Outcome.SKIPPED_CLASS] == 1, name


def test_a_regular_class_at_even_yehuda_still_gets_the_wod():
    for name in ("CrossFit", "Open Gym", "Endurance", None):
        counts, garmin, strava, _ = run(even_yehuda(name))
        assert garmin.updates == [(1, "CrossFit WOD", None)], name
        assert len(strava.updates) == 1, name


def test_open_box_left_alone_on_a_day_with_a_one_off_note(monkeypatch):
    monkeypatch.setitem(config.DAY_NOTES, DAY.isoformat(), "a note")
    counts, garmin, strava, _ = run(even_yehuda("Open Box"))
    assert garmin.updates == [] and strava.updates == []


def test_only_even_yehuda_skips_open_box():
    arbox = (Box("arbox", lambda _day: WOD, lambda _day: True, lambda _day: "Open Box"),)
    _, garmin, _, _ = run(arbox)
    assert garmin.updates == [(1, "CrossFit WOD", None)]


def test_the_real_boxes_set_open_box_on_even_yehuda_only():
    from arbox_sync.cli import _boxes

    class Client:
        def get_wod(self, day): return None
        def is_registered(self, day): return False
        def was_booked(self, day): return False
        def booked_class(self, day): return None

    arbox, ey = _boxes(Client(), Client(), Client())
    assert (arbox.skips("Open Box"), ey.skips("Open Box")) == (False, True)
