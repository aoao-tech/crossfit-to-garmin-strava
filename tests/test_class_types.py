"""The class you booked decides the Garmin activity type (Strongman, Mobility), else HIIT stays."""

from datetime import date

from arbox_sync import config
from arbox_sync.arbox_client import ArboxClient, Section, Wod, booked_class_name
from arbox_sync.boostapp_client import booked_class_name as boostapp_class_name
from arbox_sync.garmin_client import Activity, GarminClient
from arbox_sync.sync import Box, Outcome, build_update, class_type, resolve, sync_day

DAY = date(2026, 12, 11)
WOD = Wod(DAY, "CrossFit WOD", (Section("Metcon", "5 ATLAS STONES", "General"),))


def act(i=1, name="HIIT", desc="", type_key="hiit"):
    return Activity(i, name, desc, type_key, "2026-12-11 18:00:00")


# --- which type a class name gets -----------------------------------------------

def test_strongman_is_strength_training():
    assert class_type("Strongman") == "strength_training"


def test_mobility_matches_anywhere_in_the_name():
    assert class_type("Core Mobility") == "mobility"


def test_regular_or_unknown_class_keeps_hiit():
    assert class_type("CrossFit") is None
    assert class_type(None) is None
    assert class_type("") is None


def test_config_parses_word_type_pairs():
    assert config._class_types("Strongman=strength_training, mobility = mobility,junk") == (
        ("strongman", "strength_training"), ("mobility", "mobility"))


# --- the update -----------------------------------------------------------------

def test_strongman_update_changes_type_and_title_without_the_wod():
    update = build_update(act(), WOD, "Strongman")
    assert (update.name, update.type_key) == ("Strongman", "strength_training")
    assert update.description == config.SYNC_FOOTER  # the day's WOD isn't what you did


def test_no_strength_or_mobility_class_gets_the_days_wod():
    for name in ("Weightlifting", "Strongman", "Strength", "Olympic Lifting", "Core Mobility", "Stretch"):
        update = build_update(act(), WOD, name)
        assert update.description == config.SYNC_FOOTER, name
        assert update.name == name, name


def test_regular_class_update_keeps_type_and_title():
    update = build_update(act(), WOD, "CrossFit")
    assert (update.name, update.type_key) == ("CrossFit WOD", None)


def test_unknown_class_update_keeps_type_and_title():
    update = build_update(act(), WOD, None)
    assert (update.name, update.type_key) == ("CrossFit WOD", None)


# --- end to end with fakes ------------------------------------------------------------

class FakeGarmin:
    def __init__(self, activities):
        self.activities, self.updates = activities, []

    def list_activities(self, day):
        return self.activities

    def update_activity(self, activity_id, *, name, description, type_key=None):
        self.updates.append((activity_id, name, type_key))


def box(class_name, raises=None):
    def booked_class(_day):
        if raises:
            raise raises
        return class_name
    return (Box("arbox", lambda _day: WOD, lambda _day: True, booked_class),)


def test_sync_writes_the_type_for_a_strongman_class():
    garmin = FakeGarmin((act(),))
    assert sync_day(DAY, garmin, box("Strongman"), dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "Strongman", "strength_training")]


def test_dry_run_changes_nothing():
    garmin = FakeGarmin((act(),))
    assert sync_day(DAY, garmin, box("Core Mobility"), dry_run=True) == Outcome.WOULD_UPDATE
    assert garmin.updates == []


def test_failed_name_lookup_keeps_hiit_and_still_writes_the_wod():
    garmin = FakeGarmin((act(),))
    assert sync_day(DAY, garmin, box(None, raises=RuntimeError("boom")), dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "CrossFit WOD", None)]


def test_box_without_a_name_source_keeps_hiit():
    resolved = resolve(DAY, (Box("arbox", lambda _day: WOD, lambda _day: True),))
    assert resolved.class_name is None


def test_gym_strength_and_cardio_are_never_touched():
    garmin = FakeGarmin((act(type_key="strength_training", name="Strength"),
                         act(2, type_key="indoor_cardio", name="Indoor Cardio")))
    assert sync_day(DAY, garmin, box("Strongman"), dry_run=False) == Outcome.NO_TRAINING
    assert garmin.updates == []


# --- reading the booked class name ------------------------------------------------------

def test_arbox_booked_class_name():
    classes = [{"user_booked": None, "box_categories": {"name": "CrossFit"}},
               {"user_booked": 777, "box_categories": {"name": "Core Mobility"}}]
    assert booked_class_name(classes) == "Core Mobility"


def test_arbox_name_unknown_when_nothing_or_two_booked():
    assert booked_class_name([{"user_booked": None, "box_categories": {"name": "X"}}]) is None
    two = [{"user_booked": 1, "class_name": "A"}, {"user_booked": 2, "class_name": "B"}]
    assert booked_class_name(two) is None
    assert booked_class_name(None) is None


def test_boostapp_booked_class_name():
    classes = [{"startDate": "2026-12-11", "className": "CrossFit", "isClientRegistered": False},
               {"startDate": "2026-12-11", "className": "Strongman", "isClientRegistered": True},
               {"startDate": "2026-12-12", "className": "Mobility", "isClientRegistered": True}]
    assert boostapp_class_name(classes, DAY) == "Strongman"
    assert boostapp_class_name(classes, date(2026, 12, 10)) is None


class FakeSession:
    def __init__(self):
        self.calls = 0

    def post(self, url, json, headers, timeout):
        self.calls += 1

        class Resp:
            status_code = 200

            @staticmethod
            def json():
                return {"data": [{"user_booked": 5, "box_categories": {"name": "Strongman"}}]}
        return Resp()


def test_arbox_reads_the_schedule_once_for_booking_and_name():
    session = FakeSession()
    client = ArboxClient("token", session=session)
    assert client.is_registered(DAY) is True
    assert client.booked_class(DAY) == "Strongman"
    assert session.calls == 1


# --- the Garmin call ----------------------------------------------------------------------

class FakeApi:
    def __init__(self):
        self.sent = []

    def get_activity_types(self):
        return [{"typeId": 13, "typeKey": "strength_training", "parentTypeId": 29},
                {"typeId": 99, "typeKey": "hiit", "parentTypeId": 29}]

    def update_activity(self, activity_id, fields):
        self.sent.append((activity_id, fields))


def test_garmin_sends_type_with_name_and_description_in_one_call():
    api = FakeApi()
    GarminClient(api).update_activity(1, name="Strongman", description="d", type_key="strength_training")
    assert api.sent == [(1, {"activityName": "Strongman", "description": "d",
                             "activityTypeDTO": {"typeId": 13, "typeKey": "strength_training",
                                                 "parentTypeId": 29}})]


def test_garmin_unknown_type_still_writes_the_wod():
    api = FakeApi()
    GarminClient(api).update_activity(1, name="Mobility", description="d", type_key="no_such_type")
    assert api.sent == [(1, {"activityName": "Mobility", "description": "d"})]


# --- a class with its own type but no WOD posted ------------------------------------

def test_mobility_without_a_wod_still_gets_its_type_and_title():
    update = build_update(act(), None, "Core Mobility")
    assert (update.name, update.type_key) == ("Core Mobility", "mobility")
    assert update.description == config.SYNC_FOOTER  # the marker: never touched again


def test_regular_class_without_a_wod_is_left_alone():
    assert build_update(act(), None, "CrossFit") is None
    assert build_update(act(), None, None) is None


def test_sync_sets_the_type_of_a_mobility_class_with_no_wod():
    garmin = FakeGarmin((act(),))
    boxes = (Box("arbox", lambda _day: None, lambda _day: True, lambda _day: "Core Mobility"),)
    assert sync_day(DAY, garmin, boxes, dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "Core Mobility", "mobility")]


def test_sync_with_no_wod_and_a_regular_class_writes_nothing():
    garmin = FakeGarmin((act(),))
    boxes = (Box("arbox", lambda _day: None, lambda _day: True, lambda _day: "CrossFit"),)
    assert sync_day(DAY, garmin, boxes, dry_run=False) == Outcome.NO_WOD
    assert garmin.updates == []


# --- the name is matched loosely: any case, spacing, punctuation, English or Hebrew --------

def test_a_word_is_found_however_the_box_writes_it():
    for name in ("Core and Mobility", "core & mobility", "MOBILITY", "Core-Mobility", "מוביליטי", "ניידות וליבה"):
        assert class_type(name) == "mobility", name
    for name in ("Strongman", "Strong Man", "strong-man", "סטרונגמן", "אימון כוח"):
        assert class_type(name) == "strength_training", name


def test_an_unknown_class_name_just_stays_hiit():
    assert class_type("קרוספיט") is None
    assert class_type("Open Box") is None


def test_config_takes_several_words_per_type():
    assert config._class_types("strong man|כוח=strength_training,Mobility=mobility") == (
        ("strongman", "strength_training"), ("כוח", "strength_training"), ("mobility", "mobility"))


# --- only a HIIT from the watch is ever touched --------------------------------------

def test_mobility_recorded_on_the_watch_is_never_touched_even_with_a_mobility_class_booked():
    garmin = FakeGarmin((act(name="Mobility", type_key="mobility"),))
    boxes = (Box("arbox", lambda _day: WOD, lambda _day: True, lambda _day: "Core and Mobility"),)
    assert sync_day(DAY, garmin, boxes, dry_run=False) == Outcome.NO_TRAINING
    assert garmin.updates == []


def test_strength_recorded_on_the_watch_is_never_touched_even_with_a_strongman_class_booked():
    garmin = FakeGarmin((act(name="Strength", type_key="strength_training"),))
    boxes = (Box("arbox", lambda _day: WOD, lambda _day: True, lambda _day: "Strongman"),)
    assert sync_day(DAY, garmin, boxes, dry_run=False) == Outcome.NO_TRAINING
    assert garmin.updates == []


# --- extra words and small typos ------------------------------------------------------

def test_extra_words_around_the_keyword_still_match():
    for name in ("Mobility and Core", "Mobility & Flex", "מוביליטי וליבה", "מוביליטי אנד קור"):
        assert class_type(name) == "mobility", name
    for name in ("Strongman Workout", "Strong-Man WOD"):
        assert class_type(name) == "strength_training", name


def test_one_typo_in_a_long_keyword_still_matches():
    for name in ("mobiliti", "Mobilty", "Mobillity", "מובליטי"):
        assert class_type(name) == "mobility", name
    for name in ("Strongmen", "Stongman"):
        assert class_type(name) == "strength_training", name


def test_ordinary_crossfit_class_names_never_match():
    for name in ("CrossFit", "WOD", "Open Gym", "Gymnastics", "Endurance", "Hyrox",
                 "Foundations", "Barbell Club", "Metcon", "Engine", "Bootcamp",
                 "Functional", "Community WOD", "Competition Class", "Kids", "Teens",
                 "קרוספיט", "ג'ימנסטיקס", "סיבולת", "אופן בוקס", "מתחילים"):
        assert class_type(name) is None, name


def test_flexibility_is_mobility():
    for name in ("Core and Flexibility", "Flexibility", "Flexability", "גמישות וליבה"):
        assert class_type(name) == "mobility", name


def test_strength_is_strength_training():
    for name in ("Strength & Metcon", "Strength", "אימון כוח"):
        assert class_type(name) == "strength_training", name


def test_weightlifting_and_powerlifting_are_strength_training():
    for name in ("Weightlifting", "Weight Lifting", "Olympic Lifting", "Powerlifting", "Power Lifting",
                 "אולימפי", "הרמת משקולות", "הרמה אולימפית"):
        assert class_type(name) == "strength_training", name


def test_any_lifting_class_is_strength_training():
    for name in ("W.LIFTING", "W. Lifting", "Lifting", "Barbell Lifting", "Liftng"):
        assert class_type(name) == "strength_training", name


def test_stretching_is_mobility():
    for name in ("Stretch", "Stretching", "מתיחות", "מתיחה וליבה"):
        assert class_type(name) == "mobility", name


# --- a strength or mobility class never gets the day's WOD -------------------------------

class FullGarmin(FakeGarmin):
    def update_activity(self, activity_id, *, name, description, type_key=None):
        self.updates.append((activity_id, name, description, type_key))


def test_sync_writes_no_wod_for_a_weightlifting_class():
    garmin = FullGarmin((act(),))
    assert sync_day(DAY, garmin, box("Weightlifting"), dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "Weightlifting", config.SYNC_FOOTER, "strength_training")]


def test_the_wod_isnt_even_read_for_a_strength_class():
    def no_wod(_day):
        raise AssertionError("the WOD was read")
    resolved = resolve(DAY, (Box("ey", no_wod, lambda _day: True, lambda _day: "Weightlifting"),))
    assert (resolved.wod, resolved.class_name, resolved.wod_failed) == (None, "Weightlifting", False)


def test_a_broken_wod_site_doesnt_stop_a_mobility_class():
    def broken(_day):
        raise RuntimeError("502")
    garmin = FullGarmin((act(),))
    boxes = (Box("ey", broken, lambda _day: True, lambda _day: "Core Mobility"),)
    assert sync_day(DAY, garmin, boxes, dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "Core Mobility", config.SYNC_FOOTER, "mobility")]


def test_a_day_note_isnt_written_into_a_strength_class(monkeypatch):
    monkeypatch.setitem(config.DAY_NOTES, DAY.isoformat(), "one-off note")
    garmin = FullGarmin((act(),))
    assert sync_day(DAY, garmin, box("Strongman"), dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "Strongman", config.SYNC_FOOTER, "strength_training")]


def test_a_regular_class_still_gets_the_wod():
    garmin = FullGarmin((act(),))
    assert sync_day(DAY, garmin, box("CrossFit"), dry_run=False) == Outcome.UPDATED
    assert garmin.updates == [(1, "CrossFit WOD", f"{WOD.text}\n\n{config.SYNC_FOOTER}", None)]
