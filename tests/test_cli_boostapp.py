import json
from collections import Counter
from datetime import date

from click.testing import CliRunner

from arbox_sync import cli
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


def test_second_box_without_a_boostapp_login_cant_tell():
    boxes = cli._boxes(FakeArbox(), FakeCrossFitEy(), None)
    assert boxes[1].was_booked(date(2026, 12, 6)) is None
    assert boxes[1].booked_class is None


# --- sync: alerts -------------------------------------------------------------

def _patch_sync(monkeypatch, boostapp, counts):
    monkeypatch.setattr(cli, "run_sync", lambda *a, **k: Counter(counts))
    monkeypatch.setattr(cli, "_garmin", lambda: object())
    monkeypatch.setattr(cli, "_arbox", lambda: FakeArbox())
    monkeypatch.setattr(cli, "_crossfitey", lambda: FakeCrossFitEy())
    monkeypatch.setattr(cli, "_boostapp", lambda: boostapp)
    monkeypatch.setattr(cli, "_strava", lambda: None)


def test_rejected_boostapp_login_fails_the_run(monkeypatch):
    _patch_sync(monkeypatch, FakeBoostapp(auth_failed=True), {Outcome.NO_BOX: 1})
    result = CliRunner().invoke(cli.main, ["sync", "--apply"])
    assert result.exit_code == cli.EXIT_AUTH
    assert "Boostapp login was rejected" in result.output


def test_unclear_box_days_are_reported(monkeypatch):
    _patch_sync(monkeypatch, FakeBoostapp(), {Outcome.NO_BOX: 1, Outcome.NO_TRAINING: 4})
    result = CliRunner().invoke(cli.main, ["sync"])
    assert result.exit_code == cli.EXIT_NO_CLASS, result.output
    assert "no_box=1" in result.output
    assert "a login most likely expired" in result.output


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
