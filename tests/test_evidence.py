import pytest
from debugloop_core import evidence, tasks
from debugloop_core.state import database, get_run


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setenv("DEBUGLOOP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEBUGLOOP_DATA_ROOT", str(tmp_path))
    (tmp_path / "log.txt").write_text("example\nline 2")
    with database(write=True) as db:
        tasks.create(
            db, "Example", str(tmp_path), "openharmony", "", "investigation", 0, 0, "client"
        )
        yield db


def test_file_and_snapshot(journal, tmp_path):
    db = journal
    for save in (False, True):
        evidence.register(
            db, get_run(db, 1), "client", "log", "log.txt", "confirmed", first_line=2, snapshot=save
        )
    (tmp_path / "log.txt").write_text("changed")
    assert evidence.inspect(db, 1, 1)["state"] == "changed"
    with pytest.raises(ValueError):
        evidence.validate_stage(db, 1, "report", {"evidence_ids": [1]})
    (tmp_path / "log.txt").unlink()
    assert evidence.inspect(db, 1, 2)["state"] == "snapshot"
    with pytest.raises(ValueError):
        evidence.inspect(db, 2, 2)


def test_limits_and_links(journal, monkeypatch):
    db = journal
    monkeypatch.setenv("DEBUGLOOP_SNAPSHOT_MAX_BYTES", "1")
    for location in ("log.txt", "https://example.org/log", "../bad"):
        with pytest.raises((ValueError, FileNotFoundError)):
            evidence.register(
                db, get_run(db, 1), "client", "log", location, "confirmed", snapshot=True
            )
    entry = evidence.register(
        db, get_run(db, 1), "client", "url", "https://example.org/log", "confirmed"
    )
    assert entry["evidence"]["state"] == "link_only"
    assert not entry["evidence"]["valid"]
