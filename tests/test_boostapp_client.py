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
