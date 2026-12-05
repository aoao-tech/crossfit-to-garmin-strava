from datetime import date

from arbox_sync.arbox_client import ArboxAuthError, Section, Wod, registration_found
from arbox_sync.garmin_client import Activity
from arbox_sync.sync import DEFAULT_BOX, Box, Outcome, pick_box, resolve, sync_day

DAY = date(2026, 11, 23)
ARBOX_WOD = Wod(DAY, "CrossFit WOD", (Section("Metcon", "ARBOX HOME BOX WOD", "AMRAP"),))
EY_WOD = Wod(DAY, "CrossFit WOD", (Section("Metcon", "EVEN YEHUDA WOD", "AMRAP"),))


# --- the Arbox registration signal ----------------------------------------

def test_registration_found_true_when_user_booked():
    assert registration_found([{"user_booked": 12345}])


def test_registration_found_false_when_not_booked():
    assert not registration_found([{"user_booked": None}, {"user_booked": 0}])


def test_registration_found_handles_empty_and_junk():
    assert not registration_found([])
    assert not registration_found(None)
    assert not registration_found(["not a dict"])


# --- the two real boxes, with fake readers ----------------------------------

class Reader:
    """Stands in for one box's WOD source and booking check."""

    def __init__(self, wod, booked, raises=None):
        self.wod, self.booked, self.raises = wod, booked, raises
        self.wod_calls, self.booking_calls = [], []

    def get_wod(self, day):
        self.wod_calls.append(day)
        return self.wod

    def was_booked(self, day):
        self.booking_calls.append(day)
        if self.raises:
            raise self.raises
        return self.booked


def boxes(arbox_booked=True, ey_booked=None, arbox_raises=None):
    arbox = Reader(ARBOX_WOD, arbox_booked, arbox_raises)
    ey = Reader(EY_WOD, ey_booked)
    return (Box("arbox", arbox.get_wod, arbox.was_booked), Box("even_yehuda", ey.get_wod, ey.was_booked)), arbox, ey


# --- which box wins -----------------------------------------------------------

def test_a_single_box_is_used_without_a_booking_check():
    arbox = Reader(ARBOX_WOD, False)
    only = (Box("arbox", arbox.get_wod, arbox.was_booked),)
    assert resolve(DAY, only).wod is ARBOX_WOD
    assert arbox.booking_calls == []


def test_booked_at_arbox_only_uses_arbox():
    all_boxes, _, ey = boxes(arbox_booked=True, ey_booked=False)
    assert resolve(DAY, all_boxes).wod is ARBOX_WOD
    assert ey.wod_calls == []


def test_booked_at_even_yehuda_only_uses_even_yehuda():
    all_boxes, arbox, _ = boxes(arbox_booked=False, ey_booked=True)
    assert resolve(DAY, all_boxes).wod is EY_WOD
    assert arbox.wod_calls == []


def test_arbox_booked_and_even_yehuda_cant_tell_still_uses_arbox():
    # Older days: Even Yehuda can't tell, but an Arbox booking is still a clear answer.
    all_boxes, _, _ = boxes(arbox_booked=True, ey_booked=None)
    assert resolve(DAY, all_boxes).wod is ARBOX_WOD


def test_booked_nowhere_goes_to_the_default_placeholder_which_is_empty():
    assert DEFAULT_BOX is None
    all_boxes, arbox, ey = boxes(arbox_booked=False, ey_booked=False)
    assert pick_box(DAY, all_boxes) is None
    assert arbox.wod_calls == [] and ey.wod_calls == []


def test_not_booked_at_arbox_and_even_yehuda_cant_tell_is_no_guess():
    all_boxes, arbox, ey = boxes(arbox_booked=False, ey_booked=None)
    assert pick_box(DAY, all_boxes) is None
    assert arbox.wod_calls == [] and ey.wod_calls == []


def test_booked_at_both_boxes_is_no_guess():
    all_boxes, _, _ = boxes(arbox_booked=True, ey_booked=True)
    assert pick_box(DAY, all_boxes) is None


def test_a_failed_booking_check_counts_as_cant_tell_never_as_not_booked():
    all_boxes, _, _ = boxes(arbox_raises=ArboxAuthError("boom"), ey_booked=None)
    assert pick_box(DAY, all_boxes) is None
    all_boxes, _, _ = boxes(arbox_raises=RuntimeError("boom"), ey_booked=True)
    assert resolve(DAY, all_boxes).wod is EY_WOD


# --- end to end through sync_day ------------------------------------------

def _act(desc=""):
    return Activity(1, "HIIT", desc, "hiit", "2026-11-23 18:00:00")


class FakeGarmin:
    def __init__(self, acts):
        self.acts, self.updates = acts, []

    def list_activities(self, day):
        return self.acts.get(day, ())

    def update_activity(self, activity_id, *, name, description):
        self.updates.append((activity_id, name, description))


def test_sync_day_writes_even_yehuda_wod_when_booked_there():
    garmin = FakeGarmin({DAY: (_act(),)})
    all_boxes, _, _ = boxes(arbox_booked=False, ey_booked=True)
    assert sync_day(DAY, garmin, all_boxes, dry_run=False) == Outcome.UPDATED
    assert garmin.updates[0][2].startswith("Metcon\nEVEN YEHUDA WOD")


def test_sync_day_writes_arbox_wod_when_booked():
    garmin = FakeGarmin({DAY: (_act(),)})
    all_boxes, _, ey = boxes(arbox_booked=True, ey_booked=False)
    assert sync_day(DAY, garmin, all_boxes, dry_run=False) == Outcome.UPDATED
    assert "ARBOX HOME BOX WOD" in garmin.updates[0][2]
    assert ey.wod_calls == []


def test_sync_day_writes_nothing_when_no_box_is_clear():
    garmin = FakeGarmin({DAY: (_act(),)})
    all_boxes, _, _ = boxes(arbox_booked=False, ey_booked=None)
    assert sync_day(DAY, garmin, all_boxes, dry_run=False) == Outcome.NO_BOX
    assert garmin.updates == []


def test_no_training_means_no_booking_check():
    garmin = FakeGarmin({})
    all_boxes, arbox, ey = boxes()
    assert sync_day(DAY, garmin, all_boxes, dry_run=False) == Outcome.NO_TRAINING
    assert arbox.booking_calls == [] and ey.booking_calls == []
