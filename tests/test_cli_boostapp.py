import json

import pytest
from collections import Counter
from datetime import date

from click.testing import CliRunner

from arbox_sync import cli
from arbox_sync import problems as P
from arbox_sync.boostapp_client import BoostappAuthError
from arbox_sync.sync import Outcome


class FakeArbox:
    def get_wod(self, day):
        return None

    def is_registered(self, day):
        return True

    def booked_class(self, day):
        return None


class FakeCrossFitEy:
    def get_wod(self, day):
        return None

    def session_changed(self):
        return False


class FakeBoostapp:
    def __init__(self, answer=True, raises=None, auth_failed=False):
        self.answer, self.raises, self.auth_failed = answer, raises, auth_failed

    def was_booked(self, day):
        if self.raises:
            raise self.raises
        return self.answer

    def classes(self, day):
        if self.raises:
            raise self.raises
        return []

    def booked_class(self, day):
        return "Strongman"


# --- the box list -------------------------------------------------------------

def test_arbox_only_when_no_second_box():
    boxes = cli._boxes(FakeArbox(), None, None)
    assert [b.name for b in boxes] == ["arbox"]


def test_second_box_uses_the_boostapp_booking_check():
    boostapp = FakeBoostapp(answer=True)
    boxes = cli._boxes(FakeArbox(), FakeCrossFitEy(), boostapp)
    assert [b.name for b in boxes] == ["arbox", "even_yehuda"]
    assert boxes[1].was_booked(date(2026, 12, 6)) is True
    assert boxes[1].booked_class(date(2026, 12, 6)) == "Strongman"


def test_second_box_without_a_boostapp_login_is_a_failed_check():
    boxes = cli._boxes(FakeArbox(), FakeCrossFitEy(), None)
    with pytest.raises(BoostappAuthError, match="No Boostapp login is saved"):
        boxes[1].was_booked(date(2026, 12, 6))
    assert boxes[1].booked_class is None


# --- sync: alerts -------------------------------------------------------------

def _patch_sync(monkeypatch, boostapp, counts, failures=()):
    def fake_run(*_a, problems, **_k):
        for system, part, exc in failures:
            problems.failed(system, part, exc)
        return Counter(counts)

    monkeypatch.setattr(cli, "run_sync", fake_run)
    monkeypatch.setattr(cli, "_garmin", lambda: object())
    monkeypatch.setattr(cli, "_arbox", lambda: FakeArbox())
    monkeypatch.setattr(cli, "_crossfitey", lambda: FakeCrossFitEy())
    monkeypatch.setattr(cli, "_boostapp", lambda: boostapp)
    monkeypatch.setattr(cli, "_strava", lambda: None)


def test_rejected_boostapp_login_fails_the_run(monkeypatch):
    rejected = BoostappAuthError("Boostapp rejected the saved login.")
    _patch_sync(monkeypatch, FakeBoostapp(), {Outcome.NO_BOX: 1},
                [(P.EY_REGISTRATION, "checking which class you booked", rejected)])
    result = CliRunner().invoke(cli.main, ["sync", "--apply"])
    assert result.exit_code == cli.EXIT_AUTH
    assert ("FAILED: Even Yehuda registration (the Boostapp booking app): checking which class you "
            "booked failed: Boostapp rejected the saved login.") in result.output


def test_unclear_box_days_are_reported(monkeypatch):
    _patch_sync(monkeypatch, FakeBoostapp(), {Outcome.NO_BOX: 1, Outcome.NO_TRAINING: 4})

    def fake_run(*_a, problems, **_k):
        problems.add("Booking check", "finding the class you booked",
                     "Garmin has a HIIT, but no booked class was found")
        return Counter({Outcome.NO_BOX: 1, Outcome.NO_TRAINING: 4})

    monkeypatch.setattr(cli, "run_sync", fake_run)
    result = CliRunner().invoke(cli.main, ["sync"])
    assert result.exit_code == cli.EXIT_NO_CLASS, result.output
    assert "no_box=1" in result.output
    assert "FAILED: Booking check: finding the class you booked failed" in result.output


def test_each_problem_is_a_github_error_line(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _patch_sync(monkeypatch, FakeBoostapp(), {Outcome.ERROR: 2},
                [(P.EY_WORKOUTS, "reading the WOD", RuntimeError("CrossFitEY /week failed with HTTP 500")),
                 (P.GARMIN, "reading the day's activities", ConnectionError("secret-ish detail"))])
    result = CliRunner().invoke(cli.main, ["sync", "--apply"])
    assert result.exit_code == cli.EXIT_PROBLEM
    assert ("::error title=Even Yehuda workouts (the CrossFitEY WOD site)::Even Yehuda workouts (the "
            "CrossFitEY WOD site): reading the WOD failed: CrossFitEY /week failed with HTTP 500") in result.output
    assert "::error title=Garmin::Garmin: reading the day's activities failed: unexpected error (ConnectionError)" \
        in result.output
    assert "secret-ish" not in result.output


# --- boostapp booked ------------------------------------------------------------

def test_booked_prints_true_false_or_null(monkeypatch):
    for answer in (True, False, None):
        monkeypatch.setattr(cli, "_boostapp", lambda a=answer: FakeBoostapp(answer=a))
        result = CliRunner().invoke(cli.main, ["boostapp", "booked", "--date", "2026-12-06"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == {"date": "2026-12-06", "booked": answer}


def test_booked_without_login_exits_2(monkeypatch):
    monkeypatch.setattr(cli, "_boostapp", lambda: None)
    result = CliRunner().invoke(cli.main, ["boostapp", "booked"])
    assert result.exit_code == cli.EXIT_AUTH


def test_booked_with_rejected_login_exits_2(monkeypatch):
    monkeypatch.setattr(cli, "_boostapp", lambda: FakeBoostapp(raises=BoostappAuthError("rejected")))
    result = CliRunner().invoke(cli.main, ["boostapp", "booked"])
    assert result.exit_code == cli.EXIT_AUTH


# --- boostapp login ------------------------------------------------------------

def test_login_saves_cookie_and_box_after_checking(monkeypatch, tmp_path):
    saved = {}
    monkeypatch.setattr(cli.boostapp_mod, "BoostappClient", lambda session: FakeBoostapp())
    monkeypatch.setattr(cli.boostapp_mod, "save_session", lambda s: saved.update(s) or tmp_path / "s.json")
    result = CliRunner().invoke(cli.main, ["boostapp", "login"],
                                input="Cookie: other=1; login_0000example=fake\ndemo-box-code\n")
    assert result.exit_code == 0, result.output
    assert saved == {"cookie": "login_0000example=fake", "box": "demo-box-code"}
    assert "fake" not in result.output  # the cookie value is never printed


def test_login_without_a_login_cookie_saves_nothing(monkeypatch):
    saved = {}
    monkeypatch.setattr(cli.boostapp_mod, "save_session", lambda s: saved.update(s))
    result = CliRunner().invoke(cli.main, ["boostapp", "login"], input="other=1\n")
    assert result.exit_code == cli.EXIT_AUTH
    assert saved == {}


def test_login_rejected_by_boostapp_saves_nothing(monkeypatch):
    saved = {}
    monkeypatch.setattr(cli.boostapp_mod, "BoostappClient",
                        lambda session: FakeBoostapp(raises=BoostappAuthError("rejected")))
    monkeypatch.setattr(cli.boostapp_mod, "save_session", lambda s: saved.update(s))
    result = CliRunner().invoke(cli.main, ["boostapp", "login"], input="login_x=fake\ndemo-box-code\n")
    assert result.exit_code == cli.EXIT_AUTH
    assert saved == {}


# --- boostapp save ---------------------------------------------------------------

from datetime import datetime as _dt


class _Clock:
    def __init__(self, hour):
        self.hour = hour

    def now(self, tz=None):
        return _dt(2026, 12, 6, self.hour, 0, tzinfo=tz)


class ListingBoostapp:
    def __init__(self, classes=None, raises=None):
        self._classes, self.raises = classes or [], raises

    def classes(self, day):
        if self.raises:
            raise self.raises
        return self._classes


def _patch_save(monkeypatch, tmp_path, hour, client):
    monkeypatch.setattr(cli, "datetime", _Clock(hour))
    monkeypatch.setattr(cli.boostapp_mod, "load_session", lambda: {"cookie": "a=b", "box": "x"})
    monkeypatch.setattr(cli.boostapp_mod, "BoostappClient", lambda session, **k: client)
    monkeypatch.setenv("BOOSTAPP_BOOKINGS_PATH", str(tmp_path / "b.json"))
    return tmp_path / "b.json"


BOOKED = [{"startDate": "2026-12-06", "startTime": "20:00:00", "isClientRegistered": True, "className": "Strongman"}]


def test_save_stores_todays_registration_without_printing_it(monkeypatch, tmp_path):
    path = _patch_save(monkeypatch, tmp_path, 19, ListingBoostapp(BOOKED))
    result = CliRunner().invoke(cli.main, ["boostapp", "save"])
    assert result.exit_code == 0, result.output
    assert "Saved today's registration." in result.output
    assert "Strongman" not in result.output and "true" not in result.output.lower()
    assert json.loads(path.read_text()) == {"2026-12-06": {"booked": True, "class": "Strongman"}}


def test_save_before_noon_saves_nothing(monkeypatch, tmp_path):
    path = _patch_save(monkeypatch, tmp_path, 11, ListingBoostapp(BOOKED))
    result = CliRunner().invoke(cli.main, ["boostapp", "save"])
    assert result.exit_code == 0 and "Too early" in result.output
    assert not path.exists()


def test_save_after_the_app_dropped_the_day_keeps_the_earlier_save(monkeypatch, tmp_path):
    path = _patch_save(monkeypatch, tmp_path, 22, ListingBoostapp([]))
    path.write_text(json.dumps({"2026-12-06": {"booked": True, "class": "Strongman"}}))
    result = CliRunner().invoke(cli.main, ["boostapp", "save"])
    assert result.exit_code == 0 and "nothing to save" in result.output
    assert json.loads(path.read_text()) == {"2026-12-06": {"booked": True, "class": "Strongman"}}


def test_save_with_a_rejected_login_fails_naming_the_registration_app(monkeypatch, tmp_path):
    _patch_save(monkeypatch, tmp_path, 19, ListingBoostapp(raises=BoostappAuthError("rejected")))
    result = CliRunner().invoke(cli.main, ["boostapp", "save"])
    assert result.exit_code == cli.EXIT_AUTH
    assert P.EY_REGISTRATION in result.output


def test_save_request_failure_exits_4(monkeypatch, tmp_path):
    _patch_save(monkeypatch, tmp_path, 19, ListingBoostapp(raises=RuntimeError("Boostapp classes failed with HTTP 500")))
    result = CliRunner().invoke(cli.main, ["boostapp", "save"])
    assert result.exit_code == cli.EXIT_PROBLEM and "HTTP 500" in result.output
