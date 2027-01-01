"""Versioned SQLite schema. Migrate under one reserved write lock, including the backup."""

import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

BASE = """
CREATE TABLE runs (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, workspace TEXT NOT NULL,
 platform TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 created_by TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE notes (
 run_id INTEGER REFERENCES runs(id), revision INTEGER NOT NULL, client TEXT NOT NULL,
 level TEXT NOT NULL, summary TEXT NOT NULL, evidence TEXT NOT NULL, next_action TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(run_id,revision)
);
"""

V2 = """
ALTER TABLE runs ADD COLUMN kind TEXT NOT NULL DEFAULT 'investigation';
ALTER TABLE runs ADD COLUMN parent_id INTEGER REFERENCES runs(id);
ALTER TABLE runs ADD COLUMN workflow TEXT NOT NULL DEFAULT '';
ALTER TABLE runs ADD COLUMN stage TEXT NOT NULL DEFAULT 'report';
ALTER TABLE runs ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE runs ADD COLUMN outcome TEXT;
ALTER TABLE runs ADD COLUMN report_dir TEXT;
ALTER TABLE notes ADD COLUMN stage TEXT;
CREATE INDEX children ON runs(parent_id);
CREATE TABLE cases (
 id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL REFERENCES runs(id),
 owner_id INTEGER REFERENCES runs(id), module TEXT NOT NULL, suite TEXT NOT NULL,
 name TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL, source TEXT NOT NULL
);
CREATE INDEX case_report ON cases(report_id,owner_id);
CREATE INDEX case_owner ON cases(owner_id);
CREATE TABLE case_assignments (
 id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id),
 previous_id INTEGER REFERENCES runs(id), owner_id INTEGER REFERENCES runs(id),
 client TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE stage_records (
 id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), revision INTEGER NOT NULL,
 stage TEXT NOT NULL, payload TEXT NOT NULL, source TEXT NOT NULL, source_digest TEXT, active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(run_id,revision)
);
CREATE UNIQUE INDEX current_stage ON stage_records(run_id,stage) WHERE active=1;
CREATE TABLE evidence (
 id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), stage TEXT NOT NULL,
 kind TEXT NOT NULL, level TEXT NOT NULL, location TEXT NOT NULL, first_line INTEGER, last_line INTEGER,
 sha256 TEXT, size INTEGER, snapshot TEXT, source_sha TEXT, product TEXT, serial TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX run_evidence ON evidence(run_id);
CREATE TABLE evidence_links (
 evidence_id INTEGER NOT NULL REFERENCES evidence(id), run_id INTEGER NOT NULL REFERENCES runs(id),
 revision INTEGER NOT NULL, role TEXT NOT NULL, case_id INTEGER REFERENCES cases(id)
);
CREATE INDEX link_record ON evidence_links(run_id,revision);
CREATE TABLE authorizations (
 id INTEGER PRIMARY KEY, scope TEXT NOT NULL, client TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE authorization_runs (
 authorization_id INTEGER NOT NULL REFERENCES authorizations(id),
 run_id INTEGER NOT NULL REFERENCES runs(id), revoked_reason TEXT,
 PRIMARY KEY(authorization_id,run_id)
);
CREATE TABLE events (
 run_id INTEGER NOT NULL REFERENCES runs(id), revision INTEGER NOT NULL,
 client TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(run_id,revision)
);
"""


def migrate(db: sqlite3.Connection, path: Path):
    if db.execute("PRAGMA user_version").fetchone()[0] == 2:
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 2:
            return
        if version not in (0, 1):
            raise RuntimeError("Unsupported DebugLoop database version")
        if version == 1:
            backup = path.with_name(f"debugloop.v1-{uuid4().hex}.db")
            # A second reader sees the last committed WAL snapshot while writes are excluded.
            with (
                closing(sqlite3.connect(path)) as reader,
                closing(sqlite3.connect(backup)) as target,
            ):
                reader.backup(target)
                if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Invalid v1 backup")
        # executescript would implicitly commit and break atomic DDL.
        for statement in ((BASE if version == 0 else "") + V2).split(";"):
            if statement.strip():
                db.execute(statement)
        db.execute("UPDATE runs SET workflow=platform")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Invalid references during migration")
        db.execute("PRAGMA user_version=2")
