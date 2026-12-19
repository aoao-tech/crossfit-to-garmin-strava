from datetime import date

from click.testing import CliRunner

from arbox_sync import cli
from arbox_sync.arbox_client import ArboxAuthError
from arbox_sync.sync import Outcome


def _patch(monkeypatch, seen, error=None):
    def fake_run(end_day, *, days, garmin, boxes, strava, dry_run, problems=None):
        if error:
            raise error
        seen.update(end_day=end_day, days=days, dry_run=dry_run)
        from collections import Counter
        return Counter({Outcome.UPDATED: 1, Outcome.NO_TRAINING: days - 1})

    monkeypatch.setattr(cli, "run_sync", fake_run)
    monkeypatch.setattr(cli, "_garmin", lambda: object())
    monkeypatch.setattr(cli, "_arbox", lambda: object())
    monkeypatch.setattr(cli, "_crossfitey", lambda: None)
    monkeypatch.setattr(cli, "_boostapp", lambda: None)
    monkeypatch.setattr(cli, "_boxes", lambda *_clients: ())
    monkeypatch.setattr(cli, "_strava", lambda: None)


def test_sync_is_dry_run_by_default(monkeypatch):
    seen = {}
    _patch(monkeypatch, seen)
    result = CliRunner().invoke(cli.main, ["sync", "--date", "2026-11-22"])
    assert result.exit_code == 0, result.output
    assert seen == {"end_day": date(2026, 11, 22), "days": 5, "dry_run": True}
    assert "DRY RUN" in result.output


def test_sync_apply_and_backfill(monkeypatch):
    seen = {}
    _patch(monkeypatch, seen)
    result = CliRunner().invoke(cli.main, ["sync", "--apply", "--backfill", "10", "--date", "2026-11-22"])
    assert result.exit_code == 0, result.output
    assert seen["dry_run"] is False and seen["days"] == 10
    assert "updated=1" in result.output and "no_training=9" in result.output


def test_sync_auth_error_exits_2(monkeypatch):
    _patch(monkeypatch, {}, error=ArboxAuthError("Arbox rejected the saved token."))
    result = CliRunner().invoke(cli.main, ["sync", "--apply"])
    assert result.exit_code == 2
    assert "Arbox rejected" in result.output


def _patch_lost_day(monkeypatch, tmp_path, lost_day):
    _patch(monkeypatch, {})

    def fake_run(end_day, *, days, garmin, boxes, strava, dry_run, problems=None):
        from collections import Counter
        problems.add("Booking check", "finding the class you booked", "no booked class", day=lost_day)
        return Counter({Outcome.NO_BOX: 1})

    monkeypatch.setattr(cli, "run_sync", fake_run)
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 12, 18))
    path = tmp_path / "reported_days.json"
    monkeypatch.setenv("REPORTED_DAYS_PATH", str(path))
    return path


def test_a_lost_day_fails_one_run_only(monkeypatch, tmp_path):
    path = _patch_lost_day(monkeypatch, tmp_path, date(2026, 12, 16))
    first = CliRunner().invoke(cli.main, ["sync", "--apply", "--date", "2026-12-18"])
    assert first.exit_code == cli.EXIT_PROBLEM
    assert path.read_text() == '["2026-12-16"]'
    second = CliRunner().invoke(cli.main, ["sync", "--apply", "--date", "2026-12-18"])
    assert second.exit_code == 0
    assert "already reported" in second.output


def test_a_dry_run_still_shows_a_lost_day_and_stores_nothing(monkeypatch, tmp_path):
    path = _patch_lost_day(monkeypatch, tmp_path, date(2026, 12, 16))
    path.write_text('["2026-12-16"]')
    result = CliRunner().invoke(cli.main, ["sync", "--date", "2026-12-18"])
    assert result.exit_code == cli.EXIT_PROBLEM
    assert path.read_text() == '["2026-12-16"]'


def test_old_reported_days_are_dropped(monkeypatch, tmp_path):
    path = _patch_lost_day(monkeypatch, tmp_path, date(2026, 12, 18))
    path.write_text('["2026-11-01", "2026-12-16"]')
    CliRunner().invoke(cli.main, ["sync", "--apply", "--date", "2026-12-18"])
    assert path.read_text() == '["2026-12-16", "2026-12-18"]'
