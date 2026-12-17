import json
from datetime import date

import pytest

from arbox_sync.boostapp_client import (
    BoostappAuthError,
    BoostappClient,
    booked_on,
    load_session,
    login_cookie,
    parse_session,
    save_session,
)

TODAY = date(2026, 12, 6)
SESSION = {"cookie": "login_0000example=fake-value%3D%3D", "box": "demo-box-code"}


def cls(day="2026-12-06", time="09:00:00", registered=False):
    return {"startDate": day, "startTime": time, "isClientRegistered": registered}


# --- reading the class list ------------------------------------------------

def test_booked_when_a_class_that_day_is_registered():
    assert booked_on([cls(time="07:00:00"), cls(registered=True)], TODAY) is True


def test_not_booked_when_the_day_is_listed_but_nothing_registered():
    assert booked_on([cls(), cls(time="18:00:00")], TODAY) is False


def test_a_booking_on_another_day_does_not_count():
    assert booked_on([cls(), cls(day="2026-12-07", registered=True)], TODAY) is False


def test_cant_tell_when_the_day_is_not_listed():
    assert booked_on([cls(day="2026-12-07", registered=True)], TODAY) is None
    assert booked_on([], TODAY) is None


def test_junk_entries_are_ignored():
    assert booked_on(["junk", None, {"startDate": "2026-12-06", "isClientRegistered": "yes"}], TODAY) is False


# --- the saved login ---------------------------------------------------------

def test_parse_session_accepts_cookie_and_box():
    assert parse_session(json.dumps(SESSION)) == SESSION


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"cookie": "x"}', '{"cookie": "noequals", "box": "b"}',
                                  '{"cookie": "a=b", "box": ""}'])
def test_parse_session_rejects_malformed(text):
    with pytest.raises(BoostappAuthError):
        parse_session(text)


def test_malformed_session_error_never_echoes_the_value():
    with pytest.raises(BoostappAuthError) as err:
        parse_session('{"cookie": "secretvalue", "box": "b"}')
    assert "secretvalue" not in str(err.value)


def test_login_cookie_picks_the_login_cookie_from_a_header():
    header = "Cookie: BoostApp_session=abc; login_0000example=fake-value%3D%3D; boostapp_lang=he"
    assert login_cookie(header) == "login_0000example=fake-value%3D%3D"
    assert login_cookie("login_0000example=v") == "login_0000example=v"
    assert login_cookie("BoostApp_session=abc") is None


def test_save_and_load_roundtrip(tmp_path, monkeypatch):
    monkeypatch.delenv("BOOSTAPP_SESSION", raising=False)
    path = save_session(SESSION, tmp_path / "s.json")
    assert load_session(path) == SESSION


def test_env_var_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOSTAPP_SESSION", json.dumps(SESSION))
    assert load_session(tmp_path / "missing.json") == SESSION


def test_missing_session_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("BOOSTAPP_SESSION", raising=False)
    with pytest.raises(BoostappAuthError):
        load_session(tmp_path / "missing.json")


# --- the booking check -----------------------------------------------------

class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload


class FakeHttp:
    def __init__(self, response=None):
        self.response, self.posts = response, []
        self.headers, self.cookies = {}, FakeCookies()

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json))
        return self.response


class FakeCookies:
    def __init__(self):
        self.items = {}

    def set(self, name, value, **_kw):
        self.items[name] = value


def client(payload=None, status=200):
    http = FakeHttp(FakeResponse(payload, status))
    return BoostappClient(SESSION, http=http), http


def test_sends_the_saved_cookie_and_box_code():
    c, http = client({"success": True, "data": {"classes": [cls(registered=True)]}})
    assert c.was_booked(TODAY, today=TODAY) is True
    assert http.cookies.items == {"login_0000example": "fake-value%3D%3D"}
    url, body = http.posts[0]
    assert url.endswith("/controllerAction/OrderClasses.php")
    assert body["action"] == "getClassesData" and body["getUrl"] == "demo-box-code"
    assert body["start_date"] == body["end_date"] == "2026-12-06"


def test_past_day_is_cant_tell_without_asking():
    c, http = client({"success": True, "data": {"classes": []}})
    assert c.was_booked(date(2026, 12, 5), today=TODAY) is None
    assert http.posts == []


def test_rejected_login_raises_and_is_remembered():
    c, _ = client({"success": False, "message": "Trying to get property 'id' of non-object"})
    with pytest.raises(BoostappAuthError):
        c.was_booked(TODAY, today=TODAY)
    assert c.auth_failed


def test_http_error_raises_runtime_error():
    c, _ = client(None, status=502)
    with pytest.raises(RuntimeError):
        c.was_booked(TODAY, today=TODAY)
    assert not c.auth_failed


def test_network_failure_raises_runtime_error_without_details():
    import requests

    class BrokenHttp(FakeHttp):
        def post(self, url, json=None, timeout=None):
            raise requests.ConnectionError("contains login_0000example=fake-value")

    c = BoostappClient(SESSION, http=BrokenHttp())
    with pytest.raises(RuntimeError) as err:
        c.was_booked(TODAY, today=TODAY)
    assert "fake-value" not in str(err.value)
    assert not c.auth_failed


def test_non_json_reply_raises_runtime_error():
    class HtmlResponse(FakeResponse):
        def json(self):
            raise ValueError("not json")

    c = BoostappClient(SESSION, http=FakeHttp(HtmlResponse(None)))
    with pytest.raises(RuntimeError):
        c.was_booked(TODAY, today=TODAY)
    assert not c.auth_failed


def test_save_still_works_when_permissions_cant_be_set(tmp_path, monkeypatch):
    from pathlib import Path

    def refuse(self, mode):
        raise OSError("not supported")

    monkeypatch.setattr(Path, "chmod", refuse)
    monkeypatch.delenv("BOOSTAPP_SESSION", raising=False)
    path = save_session(SESSION, tmp_path / "s.json")
    assert load_session(path) == SESSION


# --- saved registrations ----------------------------------------------------------

from arbox_sync.boostapp_client import day_answer, load_bookings, parse_bookings, record_day, save_bookings


def named(day="2026-12-06", name="Strongman", registered=True):
    return {**cls(day=day, time="20:00:00", registered=registered), "className": name}


def test_day_answer_saves_booked_and_the_class_name():
    assert day_answer([cls(), named()], TODAY) == {"booked": True, "class": "Strongman"}
    assert day_answer([cls(), named(registered=False)], TODAY) == {"booked": False, "class": None}
    assert day_answer([cls(day="2026-12-07")], TODAY) is None


def test_record_day_keeps_earlier_days_and_drops_old_ones():
    saved = {"2026-11-20": {"booked": True, "class": None}, "2026-12-05": {"booked": False, "class": None}}
    out = record_day(saved, [named()], TODAY, keep_days=10)
    assert out == {"2026-12-05": {"booked": False, "class": None},
                   "2026-12-06": {"booked": True, "class": "Strongman"}}


def test_a_registration_seen_once_stays_through_later_saves():
    saved = {"2026-12-06": {"booked": True, "class": "Strongman"}}
    assert record_day(saved, [named(registered=False)], TODAY) == saved


def test_a_later_save_catches_a_registration_made_after_the_first_save():
    saved = {"2026-12-06": {"booked": False, "class": None}}
    assert record_day(saved, [named()], TODAY) == {"2026-12-06": {"booked": True, "class": "Strongman"}}


def test_a_day_the_app_no_longer_lists_keeps_the_earlier_save():
    saved = {"2026-12-06": {"booked": True, "class": "Strongman"}}
    assert record_day(saved, [], TODAY) == saved


def test_parse_bookings_keeps_only_well_formed_days():
    text = json.dumps({"2026-12-06": {"booked": True, "class": "Mobility"}, "not-a-date": {"booked": True},
                       "2026-12-05": {"booked": "yes"}, "2026-12-04": {"booked": False}})
    assert parse_bookings(text) == {"2026-12-06": {"booked": True, "class": "Mobility"},
                                    "2026-12-04": {"booked": False, "class": None}}
    assert parse_bookings("") == {} and parse_bookings("[]") == {}


def test_bookings_round_trip_in_hebrew(tmp_path):
    saved = {"2026-12-06": {"booked": True, "class": "מוביליטי"}}
    path = save_bookings(saved, tmp_path / "b.json")
    assert load_bookings(path) == saved
    assert load_bookings(tmp_path / "missing.json") == {}


class OneCallHttp:
    """Answers the class list once with `classes`, and records calls."""

    def __init__(self, classes):
        self.headers, self.cookies, self.calls, self._classes = {}, _Cookies(), 0, classes

    def post(self, url, json=None, timeout=None):
        self.calls += 1
        return _Resp({"success": True, "data": {"classes": self._classes}})


class _Cookies:
    def set(self, *a, **k):
        pass


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


SAVED = {"2026-12-06": {"booked": True, "class": "Strongman"}, "2026-12-05": {"booked": True, "class": None}}


def test_a_saved_registration_beats_a_later_not_registered_from_the_app():
    http = OneCallHttp([named(registered=False)])
    client = BoostappClient(SESSION, http=http, saved=SAVED)
    assert client.was_booked(TODAY, today=TODAY) is True
    assert client.booked_class(TODAY, today=TODAY) == "Strongman"
    assert http.calls == 0


def test_the_live_answer_wins_over_a_saved_not_registered():
    saved = {"2026-12-06": {"booked": False, "class": None}}
    client = BoostappClient(SESSION, http=OneCallHttp([named()]), saved=saved)
    assert client.was_booked(TODAY, today=TODAY) is True
    assert client.booked_class(TODAY, today=TODAY) == "Strongman"
    client = BoostappClient(SESSION, http=OneCallHttp([named(registered=False)]), saved=saved)
    assert client.was_booked(TODAY, today=TODAY) is False


def test_the_saved_answer_is_used_once_the_app_drops_the_day():
    client = BoostappClient(SESSION, http=OneCallHttp([]), saved=SAVED)
    assert client.was_booked(TODAY, today=TODAY) is True
    assert client.booked_class(TODAY, today=TODAY) == "Strongman"


def test_a_past_day_uses_the_save_without_asking_the_app():
    http = OneCallHttp([])
    client = BoostappClient(SESSION, http=http, saved=SAVED)
    assert client.was_booked(date(2026, 12, 5), today=TODAY) is True
    assert client.booked_class(date(2026, 12, 5), today=TODAY) is None
    assert client.was_booked(date(2026, 12, 4), today=TODAY) is None
    assert http.calls == 0


def test_nothing_saved_and_not_listed_is_still_cant_tell():
    client = BoostappClient(SESSION, http=OneCallHttp([]))
    assert client.was_booked(TODAY, today=TODAY) is None
