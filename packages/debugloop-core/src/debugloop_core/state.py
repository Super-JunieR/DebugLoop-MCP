"""Local task journal. Each successful append creates exactly one new revision."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def database():
    root = Path(
        os.getenv("DEBUGLOOP_STATE_DIR") or Path.home() / ".local/state/debugloop"
    ).expanduser()
    if not root.is_absolute():
        raise ValueError("DEBUGLOOP_STATE_DIR must be absolute")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "debugloop.db", timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL, workspace TEXT NOT NULL,
                    platform TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS notes (
                    run_id INTEGER REFERENCES runs(id), revision INTEGER NOT NULL,
                    client TEXT NOT NULL, level TEXT NOT NULL, summary TEXT NOT NULL,
                    evidence TEXT NOT NULL, next_action TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(run_id,revision)
                );
                PRAGMA user_version=1;
                COMMIT;
            """)
        elif version != 1:
            raise RuntimeError("Unsupported DebugLoop database version")
        with db:
            yield db


def get_run(db, run_id: int) -> dict:
    row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown run_id. Use workflow_list.")
    return dict(row)


def append(
    db,
    run_id: int,
    revision: int,
    client: str,
    level: str,
    summary: str,
    evidence: str,
    next_action: str,
):
    changed = db.execute(
        """UPDATE runs SET revision=revision+1, updated_at=CURRENT_TIMESTAMP
                          WHERE id=? AND revision=?""",
        (run_id, revision),
    )
    if not changed.rowcount:
        current = get_run(db, run_id)["revision"]
        raise ValueError(
            f"Stale revision. Call workflow_resume before updating revision {current}."
        )
    db.execute(
        """INSERT INTO notes(run_id,revision,client,level,summary,evidence,next_action)
                  VALUES(?,?,?,?,?,?,?)""",
        (run_id, revision + 1, client, level, summary, evidence, next_action),
    )
    return get_run(db, run_id)
