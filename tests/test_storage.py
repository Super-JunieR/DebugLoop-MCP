import sqlite3
from contextlib import closing

import pytest
from debugloop_core import migrations
from debugloop_core.state import database, get_run


@pytest.mark.parametrize("broken", [False, True])
def test_wal_migration_and_rollback(monkeypatch, tmp_path, broken):
    monkeypatch.setenv("DEBUGLOOP_STATE_DIR", str(tmp_path))
    with closing(sqlite3.connect(tmp_path / "debugloop.db")) as old:
        old.execute("PRAGMA journal_mode=WAL")
        old.executescript(
            migrations.BASE
            + """
        INSERT INTO runs(id,title,workspace,platform,created_by,revision)
        VALUES(9,'old','/work','openharmony','first',4);
        INSERT INTO notes(run_id,revision,client,level,summary,evidence,next_action)
        VALUES(9,4,'first','confirmed','issue','test.log:42','');
        PRAGMA user_version=1;
        """
        )
        if broken:
            monkeypatch.setattr(migrations, "V2", migrations.V2 + "INVALID DDL;")
            with pytest.raises(sqlite3.OperationalError), database():
                pass
            assert old.execute("PRAGMA user_version").fetchone()[0] == 1
            assert "stage" not in {r[1] for r in old.execute("PRAGMA table_info(runs)")}
        else:
            with database() as new:
                run = get_run(new, 9)
                assert (run["revision"], run["kind"], run["status"]) == (
                    4,
                    "investigation",
                    "pending",
                )
                assert new.execute("SELECT evidence FROM notes").fetchone()[0] == "test.log:42"
            assert old.execute("PRAGMA user_version").fetchone()[0] == 2
        (backup,) = tmp_path.glob("debugloop.v1-*.db")
        with closing(sqlite3.connect(backup)) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 1
            assert db.execute("SELECT evidence FROM notes").fetchone()[0] == "test.log:42"
