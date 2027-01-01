"""Local evidence references. URLs are never dereferenced or treated as verified files."""

import gzip
import hashlib
import io
import os
import re
from urllib.parse import urlsplit
from uuid import uuid4

from .analyzers import data_path
from .state import bump, state_root
from .tasks import assigned
from .workflow import definition


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def local(path):
    candidate = data_path(path)
    if not candidate.is_file() or candidate.is_relative_to(state_root().resolve()):
        raise ValueError("Use a regular file outside DebugLoop's private state")
    if any(p in (".ssh", ".gnupg", ".aws", ".git") for p in candidate.parts) or re.search(
        r"(?i)(^\.env|credential|^id_rsa|^id_ed25519|\.(key|pem|env|p12)$)", candidate.name
    ):
        raise ValueError("Do not register credential files")
    return candidate


def save_snapshot(path, run_id):
    limit = int(os.getenv("DEBUGLOOP_SNAPSHOT_MAX_BYTES", "10485760"))
    if not path.stat().st_size:
        raise ValueError("Empty file is not evidence")
    if limit <= 0 or path.stat().st_size > limit:
        raise ValueError("Snapshot size limit exceeded")
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Snapshot size limit exceeded")
    inspected = content
    if path.suffix == ".gz":
        with gzip.GzipFile(fileobj=io.BytesIO(content)) as stream:
            inspected = stream.read(limit + 1)
        if len(inspected) > limit:
            raise ValueError("Expanded snapshot size limit exceeded")
    if re.search(
        rb"(?i)(BEGIN [A-Z ]*PRIVATE KEY|glpat-|github_pat_|authorization:\s*(basic|bearer)|(?:password|access_token)\s*[:=]\s*\S+)",
        inspected,
    ):
        raise ValueError("Redact credentials before saving a snapshot")
    root = state_root()
    folder = root / "runs" / str(run_id) / "evidence"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("Invalid snapshot directory")
    target = folder / uuid4().hex
    with target.open("xb") as dst:
        dst.write(content)
    return str(target.relative_to(root)), len(content), hashlib.sha256(content).hexdigest()


def register(
    db,
    run,
    client,
    kind,
    location,
    level,
    stage="",
    case_ids=(),
    snapshot=False,
    first_line=0,
    last_line=0,
    source_sha="",
    serial="",
    product="",
):
    stage = stage or run["stage"]
    if stage not in definition(run).models or not kind.strip() or run["status"] == "cancelled":
        raise ValueError("Specify an evidence kind and valid stage on an active run")
    if (
        first_line < 0
        or last_line < 0
        or (last_line and (not first_line or first_line > last_line))
    ):
        raise ValueError("Invalid line range")
    run_id = run["id"]
    if case_ids:
        allowed = (
            assigned(db, run_id)
            if run["parent_id"]
            else [r[0] for r in db.execute("SELECT id FROM cases WHERE report_id=?", (run_id,))]
        )
        if set(case_ids) - set(allowed):
            raise ValueError("Evidence references unrelated cases")
    stored = size = checksum = None
    if "://" in location:
        url = urlsplit(location)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or url.query
            or snapshot
            or first_line
        ):
            raise ValueError(
                "Only credential-free HTTP(S) links without query strings are supported"
            )
    else:
        path = local(location)
        location = str(path)
        if first_line:
            opener = gzip.open if path.suffix == ".gz" else open
            with opener(path, "rb") as stream:
                if not any(i == (last_line or first_line) for i, _ in enumerate(stream, 1)):
                    raise ValueError("Line range exceeds file")
        if snapshot:
            stored, size, checksum = save_snapshot(path, run_id)
        else:
            size, checksum = path.stat().st_size, digest(path)
        if not size:
            raise ValueError("Empty file is not evidence")
    row = db.execute(
        """INSERT INTO evidence(run_id,stage,kind,level,location,first_line,last_line,sha256,size,
                    snapshot,source_sha,serial,product) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            run_id,
            stage,
            kind,
            level,
            location,
            first_line or None,
            last_line or first_line or None,
            checksum,
            size,
            stored,
            source_sha,
            serial,
            product,
        ),
    )
    rev = run["revision"] + 1
    db.executemany(
        "INSERT INTO evidence_links(evidence_id,run_id,revision,role,case_id) VALUES(?,?,?,'index',?)",
        [(row.lastrowid, run_id, rev, c) for c in case_ids or [None]],
    )
    return {
        "run": bump(db, run, client, "evidence_registered", evidence_id=row.lastrowid),
        "evidence": inspect(db, run_id, row.lastrowid),
    }


def inspect(db, run_id, evidence_id):
    row = db.execute(
        "SELECT * FROM evidence WHERE run_id=? AND id=?", (run_id, evidence_id)
    ).fetchone()
    if not row:
        raise ValueError("Unknown evidence for this run")
    item = dict(row)
    item["case_ids"] = [
        r[0]
        for r in db.execute(
            "SELECT case_id FROM evidence_links WHERE evidence_id=? AND case_id IS NOT NULL",
            (evidence_id,),
        )
    ]
    if not item["sha256"]:
        return {**item, "state": "link_only", "valid": False}
    try:
        path = local(item["location"])
        state = "valid" if digest(path) == item["sha256"] else "changed"
    except (OSError, ValueError):
        state = "missing_or_disallowed"
    item["original_state"] = state
    if state != "valid" and item["snapshot"]:
        try:
            path = (state_root() / item["snapshot"]).resolve(strict=True)
            if path.is_relative_to(state_root().resolve()) and digest(path) == item["sha256"]:
                state = "snapshot"
        except OSError:
            pass
    return {**item, "state": state, "valid": state in ("valid", "snapshot")}


def validate_stage(db, run_id, stage, payload):
    evidence_ids = payload["evidence_ids"]
    if len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError("Duplicate evidence")
    for key in evidence_ids:
        usage = db.execute(
            """SELECT s.active FROM evidence_links l JOIN stage_records s
                         ON s.run_id=l.run_id AND s.revision=l.revision
                         WHERE l.evidence_id=? AND l.role='stage' ORDER BY s.revision DESC LIMIT 1""",
            (key,),
        ).fetchone()
        if usage and not usage[0]:
            raise ValueError(f"Retired evidence {key}. Register fresh evidence.")
        item = inspect(db, run_id, key)
        if item["stage"] != stage or not item["valid"] or item["level"] != "confirmed":
            raise ValueError(
                f"Invalid evidence {key} for {stage}: {item['state']}, {item['level']}"
            )
        for field in ("serial", "source_sha", "product"):
            if item[field] and payload.get(field) and item[field] != payload[field]:
                raise ValueError(f"Evidence {field} mismatch")
        if item["case_ids"] and not set(item["case_ids"]).issubset(assigned(db, run_id)):
            raise ValueError("Case has been reassigned")
    return evidence_ids


def link(db, run_id, revision, role, evidence_ids):
    db.executemany(
        "INSERT INTO evidence_links(run_id,revision,role,evidence_id) VALUES(?,?,?,?)",
        [(run_id, revision, role, key) for key in evidence_ids],
    )
