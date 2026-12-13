from datetime import date

from arbox_sync import config
from arbox_sync.arbox_client import Section, Wod
from arbox_sync.garmin_client import Activity
from arbox_sync.sync import (
    Box,
    Outcome,
    build_update,
    has_sync_marker,
    is_default_name,
    run_sync,
    select_activity,
    sync_day,
)

DAY = date(2026, 11, 22)
WOD = Wod(DAY, "CrossFit WOD", (Section("Metcon", "12 SAMPLE PUSH PRESS", "AMRAP"),))


def act(i=1, name="HIIT", desc="", type_key="hiit", start="2026-11-22 18:00:00"):
    return Activity(i, name, desc, type_key, start)


# --- selection -------------------------------------------------------------

def test_no_training_activity_means_no_training():
    chosen, outcome = select_activity((act(type_key="running", name="Run"),))
    assert chosen is None and outcome == Outcome.NO_TRAINING


def test_single_hiit_is_selected():
    chosen, outcome = select_activity((act(), act(2, type_key="walking", name="Walk")))
    assert chosen.activity_id == 1 and outcome == Outcome.MATCH


def test_cardio_is_never_training():
    # Cardio is kept for workouts outside the box: the sync never touches it.
    chosen, outcome = select_activity((act(type_key="indoor_cardio", name="Indoor Cardio"),))
    assert chosen is None and outcome == Outcome.NO_TRAINING


def test_plain_cardio_does_not_count_as_training():
    # Plain cardio can be anything (e.g. training outside), so it never starts a sync.
    chosen, outcome = select_activity((act(type_key="cardio", name="Cardio"),))
    assert chosen is None and outcome == Outcome.NO_TRAINING


def test_hiit_is_picked_next_to_a_cardio_on_the_same_day():
    chosen, outcome = select_activity((act(1, type_key="indoor_cardio", name="Indoor Cardio"), act(2)))
    assert chosen.activity_id == 2 and outcome == Outcome.MATCH


def test_two_training_activities_is_ambiguous():
    chosen, outcome = select_activity((act(1), act(2)))
    assert chosen is None and outcome == Outcome.AMBIGUOUS


# --- idempotency and manual edits -----------------------------------------

def test_default_names():
    assert is_default_name("HIIT")
    assert is_default_name("Sample City HIIT")
    assert is_default_name("Cardio")
    assert is_default_name("Sample City Indoor Cardio")
    assert not is_default_name("Fran with friends")


def test_build_update_for_untouched_activity():
    update = build_update(act(), WOD)
    assert update.name == "CrossFit WOD"
    assert update.description == "Metcon\n12 SAMPLE PUSH PRESS\n\n" + config.SYNC_FOOTER


def test_already_synced_activity_is_skipped():
    assert build_update(act(desc="old\n\n" + config.SYNC_MARKER), WOD) is None


def test_manual_description_is_never_overwritten():
    assert build_update(act(desc="felt great"), WOD) is None


def test_manual_name_is_never_overwritten():
    assert build_update(act(name="Murph day"), WOD) is None


# --- one day, with fakes ---------------------------------------------------

class FakeGarmin:
    def __init__(self, acts):
        self.acts, self.updates = acts, []

    def list_activities(self, day):
        return self.acts.get(day, ())

    def update_activity(self, activity_id, *, name, description):
        self.updates.append((activity_id, name, description))


class FakeArbox:
    def __init__(self, wod=WOD):
        self.wod, self.calls = wod, []

    def get_wod(self, day):
        self.calls.append(day)
        return self.wod


def one_box(arbox):
    return (Box("arbox", arbox.get_wod, lambda _day: True),)


def test_no_training_does_not_call_arbox():
    garmin, arbox = FakeGarmin({DAY: (act(type_key="running", name="Run"),)}), FakeArbox()
    assert sync_day(DAY, garmin, one_box(arbox), dry_run=False) == Outcome.NO_TRAINING
    assert arbox.calls == []


def test_ambiguous_day_does_not_call_arbox_or_write():
    garmin, arbox = FakeGarmin({DAY: (act(1), act(2))}), FakeArbox()
    assert sync_day(DAY, garmin, one_box(arbox), dry_run=False) == Outcome.AMBIGUOUS
    assert arbox.calls == [] and garmin.updates == []


def test_already_synced_does_not_call_arbox():
    garmin, arbox = FakeGarmin({DAY: (act(desc=config.SYNC_MARKER),)}), FakeArbox()
    assert sync_day(DAY, garmin, one_box(arbox), dry_run=False) == Outcome.SKIPPED
    assert arbox.calls == []


def test_match_writes_once():
    garmin, arbox = FakeGarmin({DAY: (act(),)}), FakeArbox()
    assert sync_day(DAY, garmin, one_box(arbox), dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "CrossFit WOD", "Metcon\n12 SAMPLE PUSH PRESS\n\n" + config.SYNC_FOOTER)]


def test_dry_run_never_writes():
    garmin = FakeGarmin({DAY: (act(),)})
    assert sync_day(DAY, garmin, one_box(FakeArbox()), dry_run=True) == Outcome.WOULD_UPDATE
    assert garmin.updates == []


def test_training_but_no_wod():
    garmin = FakeGarmin({DAY: (act(),)})
    assert sync_day(DAY, garmin, one_box(FakeArbox(wod=None)), dry_run=False) == Outcome.NO_WOD
    assert garmin.updates == []


# --- window ----------------------------------------------------------------

def test_run_sync_covers_window_and_counts():
    yesterday = date(2026, 11, 21)
    garmin = FakeGarmin({DAY: (act(),), yesterday: ()})
    counts = run_sync(DAY, days=2, garmin=garmin, boxes=one_box(FakeArbox()), dry_run=False)
    assert counts[Outcome.UPDATED] == 1
    assert counts[Outcome.NO_TRAINING] == 1


# --- marker and footer ------------------------------------------------------

def test_footer_is_only_the_project_link():
    assert config.SYNC_FOOTER == f"For more info: {config.PROJECT_URL}"
    assert "Synced automatically" not in config.SYNC_FOOTER
    assert "[wod-sync]" not in config.SYNC_FOOTER


def test_activity_with_the_new_footer_counts_as_synced():
    assert has_sync_marker("some WOD\n\n" + config.SYNC_FOOTER)


def test_activity_with_the_old_markers_counts_as_synced():
    assert build_update(act(desc="old WOD\n\n[arbox-sync]"), WOD) is None
    old_footer = f"[wod-sync] Synced automatically\nFor more info: {config.PROJECT_URL}"
    assert build_update(act(desc="old WOD\n\n" + old_footer), WOD) is None
    assert has_sync_marker("[wod-sync]")


def test_a_plain_description_is_not_a_sync_marker():
    assert not has_sync_marker("felt great, more info later")


def test_day_note_goes_above_that_days_wod_only(monkeypatch):
    from arbox_sync.sync import with_day_note
    monkeypatch.setattr(config, "DAY_NOTES", {DAY.isoformat(): "Endurance: x4, no rest"})
    noted = with_day_note(DAY, WOD)
    assert noted.text.startswith("Endurance: x4, no rest\n\nMetcon\n12 SAMPLE PUSH PRESS")
    other = date(2000, 1, 1)
    assert with_day_note(other, WOD) is WOD
    assert with_day_note(DAY, None).text == "Endurance: x4, no rest"


def test_dec_13_endurance_note_is_set():
    assert "20-minute time cap" in config.DAY_NOTES["2026-12-13"]
