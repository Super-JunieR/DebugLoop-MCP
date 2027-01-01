"""One active path per run. A rewind retires a suffix, preserving its audit trail."""

import json
import subprocess
from pathlib import Path

from .. import evidence
from ..state import bump
from ..tasks import assigned
from . import definition, definitions


def history(db, run_id):
    return {
        r["stage"]: json.loads(r["payload"])
        for r in db.execute(
            "SELECT stage,payload FROM stage_records WHERE run_id=? AND active=1 ORDER BY revision",
            (run_id,),
        )
    }


def head_changed(run, payload):
    if "source_sha" not in payload or not (Path(run["workspace"]) / ".git").exists():
        return False
    try:
        current = subprocess.run(
            ["git", "-C", run["workspace"], "rev-parse", "--verify", "HEAD"],
            timeout=5,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return current.stdout.strip() != payload["source_sha"]


def invalidate(db, run_id, stage):
    db.execute(
        """UPDATE stage_records SET active=0 WHERE run_id=? AND revision>=
       (SELECT revision FROM stage_records WHERE run_id=? AND stage=? AND active=1)""",
        (run_id, run_id, stage),
    )
    db.execute(
        """UPDATE authorization_runs SET revoked_reason='baseline_changed'
                  WHERE run_id=? AND revoked_reason IS NULL""",
        (run_id,),
    )


def writable(run):
    if run["kind"] == "report" or run["status"] == "cancelled":
        raise ValueError("Choose a non-cancelled issue or investigation")


def blockers(db, run):
    if run["status"] == "cancelled":
        return ["cancelled"]
    if run["workflow"] not in definitions():
        return ["missing_provider"]
    if run["parent_id"] and not assigned(db, run["id"]):
        return ["no_assigned_cases"]
    reasons = []
    for key, item in history(db, run["id"]).items():
        if head_changed(run, item):
            reasons.append(f"{key}: stale_source")
        try:
            evidence.validate_stage(db, run["id"], key, item)
        except ValueError as exc:
            reasons.append(f"{key}: {exc}")
    return reasons


def advance(db, run, client, stage, payload_json, source):
    writable(run)
    if stage != run["stage"] or stage == "done":
        raise ValueError(f"Expected current stage {run['stage']}")
    if source not in ("manual", "external"):
        raise ValueError("Specify manual or external provenance")
    run_id = run["id"]
    cases = assigned(db, run_id)
    if run["parent_id"] and not cases:
        raise ValueError("Assign cases before triage")
    flow = definition(run)
    records = history(db, run_id)
    artifact = flow.models[stage].model_validate_json(payload_json)
    payload = artifact.model_dump()
    for key, item in {**records, stage: payload}.items():
        evidence.validate_stage(db, run_id, key, item)
        if head_changed(run, item):
            raise ValueError(f"Stale source SHA at {key}. Return to the source change.")
    target = flow.transition(stage, artifact, records, cases)
    if target.stage != "done" and target.stage not in flow.models:
        raise ValueError("Provider returned an unknown stage")
    if stage in records:
        db.execute("UPDATE stage_records SET active=0 WHERE run_id=? AND stage=?", (run_id, stage))
    db.execute(
        """INSERT INTO stage_records(run_id,revision,stage,payload,source) VALUES(?,?,?,?,?)""",
        (run_id, run["revision"] + 1, stage, json.dumps(payload, ensure_ascii=False), source),
    )
    evidence.link(db, run_id, run["revision"] + 1, "stage", artifact.evidence_ids)
    if target.stage in records and target.stage != stage:
        invalidate(db, run_id, target.stage)
    from ..authorization import grants, matches

    for item in grants(db, run_id):
        if not matches(item["scope"], {**records, stage: payload}):
            db.execute(
                "UPDATE authorization_runs SET revoked_reason='target_changed' WHERE authorization_id=? AND run_id=?",
                (item["id"], run_id),
            )
    if target.status == "completed":
        db.execute(
            "UPDATE authorization_runs SET revoked_reason='completed' WHERE run_id=? AND revoked_reason IS NULL",
            (run_id,),
        )
    db.execute(
        "UPDATE runs SET stage=?,status=?,outcome=? WHERE id=?",
        (target.stage, target.status, target.outcome, run_id),
    )
    return bump(
        db,
        run,
        client,
        "advance",
        stage=stage,
        next_stage=target.stage,
        source=source,
        outcome=target.outcome,
    )


def backtrack(db, run, client, stage, reason):
    writable(run)
    if (
        not reason.strip()
        or stage not in definition(run).rollback
        or stage not in history(db, run["id"])
    ):
        raise ValueError("Provide a reason and a previously recorded rollback stage")
    invalidate(db, run["id"], stage)
    db.execute(
        "UPDATE runs SET stage=?,status='running',outcome=NULL WHERE id=?", (stage, run["id"])
    )
    return bump(db, run, client, "backtrack", stage=stage, reason=reason)


def cancel(db, run, client, reason):
    if run["status"] in ("completed", "cancelled") or not reason.strip():
        raise ValueError("Choose an open task and specify a reason")
    if db.execute(
        "SELECT 1 FROM runs WHERE parent_id=? AND status NOT IN ('completed','cancelled')",
        (run["id"],),
    ).fetchone():
        raise ValueError("Cancel open children explicitly first")
    db.execute(
        "UPDATE authorization_runs SET revoked_reason='cancelled' WHERE run_id=? AND revoked_reason IS NULL",
        (run["id"],),
    )
    db.execute("UPDATE runs SET status='cancelled',outcome=NULL WHERE id=?", (run["id"],))
    return bump(db, run, client, "cancel", reason=reason)
