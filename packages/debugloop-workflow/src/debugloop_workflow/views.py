"""Derive effective status from current evidence, not only the last persisted verdict."""

import json

from debugloop_core import authorization, evidence, tasks
from debugloop_core.state import get_run
from debugloop_core.workflow import definitions
from debugloop_core.workflow.engine import blockers, history


def effective(db, run):
    if run["kind"] == "report":
        children = [
            effective(db, dict(row))
            for row in db.execute("SELECT * FROM runs WHERE parent_id=? ORDER BY id", (run["id"],))
        ]
        run["coverage"] = tasks.aggregate(db, run, children)
        run["children"] = children
    else:
        problems = blockers(db, run)
        if problems and run["status"] != "cancelled":
            run.update(status="blocked", outcome=None, blockers=problems)
    return run


def has_stage_evidence(db, run_id, stage):
    for row in db.execute(
        "SELECT id FROM evidence WHERE run_id=? AND stage=? AND level='confirmed' AND sha256 IS NOT NULL ORDER BY id DESC",
        (run_id, stage),
    ):
        try:
            evidence.validate_stage(db, run_id, stage, {"evidence_ids": [row[0]]})
        except ValueError:
            continue
        return True
    return False


def guidance(db, run):
    run_id = run["id"]
    stage = run["stage"]
    problems = run.get("blockers", [])
    next_tool = "workflow_advance"
    if run["status"] == "cancelled":
        next_tool = None
    elif run["status"] == "completed":
        next_tool = None
        if run["kind"] != "report" and run["outcome"] == "limited":
            next_tool = "workflow_backtrack"
    elif run["kind"] == "report":
        if not run["report_dir"]:
            next_tool = "workflow_import_report"
        elif run["coverage"]["unassigned"]:
            next_tool = "workflow_assign_cases" if run["children"] else "workflow_create"
            problems = ["unassigned_cases"]
        else:
            next_tool = "workflow_resume"
            problems = ["unfinished_children"]
    elif "no_assigned_cases" in problems:
        next_tool = "workflow_assign_cases"
    elif problems:
        next_tool = "workflow_backtrack" if "missing_provider" not in problems else None
    elif run["outcome"] == "failed":
        problems = ["previous_validation_failed"]
    flow = definitions().get(run["workflow"])
    result = {
        "run_id": run_id,
        "revision": run["revision"],
        "stage": stage,
        "next_tool": next_tool,
        "blockers": problems,
    }
    if flow and run["kind"] != "report" and stage in flow.models:
        result["required"] = flow.guide(stage)["schema"].get("required", [])
        result["stage_actions"] = flow.actions.get(stage, ())
        registered = {a for g in authorization.grants(db, run_id) for a in g["scope"]["actions"]}
        result["actions_without_grant"] = [
            a for a in result["stage_actions"] if a not in registered
        ]
        if "evidence_ids" in result["required"] and not has_stage_evidence(db, run_id, stage):
            result["blockers"] = [*problems, "missing_stage_evidence"]
            if next_tool == "workflow_advance":
                result["next_tool"] = "evidence_register"
    return result


def status(db, run_id, offset=0, limit=50):
    run = effective(db, get_run(db, run_id))
    rows = db.execute(
        """SELECT * FROM cases WHERE report_id=? OR owner_id=? ORDER BY id LIMIT ? OFFSET ?""",
        (run_id, run_id, limit + 1, offset),
    ).fetchall()
    events = []
    for row in db.execute(
        "SELECT * FROM events WHERE run_id=? ORDER BY revision DESC LIMIT 20", (run_id,)
    ):
        events.append({**dict(row), "detail": json.loads(row["detail"])})
    return {
        "run": run,
        "next": guidance(db, run),
        "cases": [dict(r) for r in rows[:limit]],
        "next_case_offset": offset + limit if len(rows) > limit else None,
        "artifacts": history(db, run_id),
        "stage_sources": {
            r["stage"]: {"source": r["source"], "revision": r["revision"], "at": r["created_at"]}
            for r in db.execute(
                "SELECT * FROM stage_records WHERE run_id=? AND active=1", (run_id,)
            )
        },
        "events": events,
        "authorizations": authorization.grants(db, run_id),
        "evidence": [
            dict(r)
            for r in db.execute(
                """SELECT id,kind,stage,level,location FROM evidence
                WHERE run_id=? ORDER BY id DESC LIMIT 20""",
                (run_id,),
            )
        ],
    }
