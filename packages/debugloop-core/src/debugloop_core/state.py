"""Local task journal. Each successful append creates exactly one new revision."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .migrations import migrate


def state_root() -> Path:
    root = Path(
        os.getenv("DEBUGLOOP_STATE_DIR") or Path.home() / ".local/state/debugloop"
    ).expanduser()
    if not root.is_absolute():
        raise ValueError("DEBUGLOOP_STATE_DIR must be absolute")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


@contextmanager
def database(*, write=False):
    root = state_root()
    with closing(sqlite3.connect(root / "debugloop.db", timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        migrate(db, root / "debugloop.db")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def event(db, run, client, action, **detail):
    db.execute(
        "INSERT INTO events(run_id,revision,client,action,detail) VALUES(?,?,?,?,?)",
        (run["id"], run["revision"], client, action, json.dumps(detail, ensure_ascii=False)),
    )


def checked(db, run_id, revision):
    run = get_run(db, run_id)
    if run["revision"] != revision:
        raise ValueError(
            f"Stale revision. Call workflow_resume before updating revision {run['revision']}."
        )
    return run


def bump(db, run, client, action, **detail):
    changed = db.execute(
        """UPDATE runs SET revision=revision+1, updated_at=CURRENT_TIMESTAMP
                        WHERE id=? AND revision=?""",
        (run["id"], run["revision"]),
    )
    if not changed.rowcount:
        raise ValueError("Stale revision. Call workflow_resume.")
    updated = get_run(db, run["id"])
    event(db, updated, client, action, **detail)
    return updated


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
    run = bump(db, checked(db, run_id, revision), client, "note", level=level)
    db.execute(
        """INSERT INTO notes(run_id,revision,client,level,summary,evidence,next_action,stage)
                  VALUES(?,?,?,?,?,?,?,?)""",
        (run_id, revision + 1, client, level, summary, evidence, next_action, run["stage"]),
    )
    return run
