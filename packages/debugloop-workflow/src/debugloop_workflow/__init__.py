"""Workflow MCP. JSON strings keep tool discovery compatible with limited schema clients."""

from pathlib import Path
from typing import Annotated, Literal

from debugloop_core import Tool, argument, authorization, serve, tasks
from debugloop_core import evidence as registry
from debugloop_core.state import append, checked, database, get_run
from debugloop_core.workflow import definition, engine
from mcp.server.fastmcp import Context

from .views import effective, guidance
from .views import status as view


def client_name(ctx: Context) -> str:
    params = ctx.session.client_params
    return params.clientInfo.name[:100] if params else "unknown"


Level = Literal["confirmed", "inferred", "unresolved"]
Limit = Annotated[int, argument(ge=1, le=100)]
Offset = Annotated[int, argument(ge=0)]
Result = dict[str, object]


def workflow_create(
    ctx: Context,
    title: Annotated[str, argument(max_length=240)],
    workspace: str,
    platform: str = "openharmony",
    kind: Literal["investigation", "report", "issue"] = "investigation",
    workflow: str = "",
    parent_id: int = 0,
    parent_revision: int = 0,
) -> Result:
    """Create an investigation or report. To create a child supply the imported report ID and revision."""
    path = Path(workspace).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Workspace must be an existing absolute directory")
    if not title.strip() or not platform.strip():
        raise ValueError("Title and platform are required")
    with database(write=True) as db:
        return tasks.create(
            db,
            title.strip(),
            str(path.resolve()),
            platform.strip(),
            workflow.strip(),
            kind,
            parent_id,
            parent_revision,
            client_name(ctx),
        )


def workflow_list(
    limit: Limit = 20,
    offset: Offset = 0,
    platform: str = "",
    stage: str = "",
    status: str = "",
    parent_id: int = 0,
) -> Result:
    """List recent tasks filtered by effective stage, status, platform or parent."""
    results = []
    with database() as db:
        for row in db.execute(
            """SELECT * FROM runs WHERE (?='' OR platform=?) AND (?=0 OR parent_id=?)
                                ORDER BY updated_at DESC,id DESC""",
            (platform, platform, parent_id, parent_id),
        ):
            run = effective(db, dict(row))
            if (stage and run["stage"] != stage) or (status and run["status"] != status):
                continue
            if offset:
                offset -= 1
                continue
            run.pop("children", None)
            results.append(run)
            if len(results) == limit:
                break
    return {"runs": results}


def workflow_resume(run_id: int, before_revision: int = 0) -> Result:
    """Get a handoff with stages, artifacts, evidence, grants and the latest 20 notes. Page via before_revision."""
    with database() as db:
        result = view(db, run_id)
        rows = db.execute(
            """SELECT * FROM notes WHERE run_id=? AND revision<?
                           ORDER BY revision DESC LIMIT 21""",
            (run_id, before_revision or result["run"]["revision"] + 1),
        ).fetchall()
        notes = []
        for row in reversed(rows[:20]):
            links = db.execute(
                "SELECT evidence_id FROM evidence_links WHERE run_id=? AND revision=? AND role='note'",
                (run_id, row["revision"]),
            )
            notes.append({**dict(row), "evidence_ids": [r[0] for r in links]})
        return {
            **result,
            "notes": notes,
            "next_before_revision": rows[19]["revision"] if len(rows) > 20 else None,
        }


def workflow_note(
    ctx: Context,
    run_id: int,
    revision: int,
    level: Level,
    summary: Annotated[str, argument(max_length=2000)],
    evidence: Annotated[str, argument(max_length=1000)] = "",
    next_action: Annotated[str, argument(max_length=500)] = "",
    evidence_ids_json: str = "[]",
) -> Result:
    """Append a short finding at the given revision. Cite confirmed facts or give the next check."""
    keys = tasks.ids(evidence_ids_json)
    if not summary.strip():
        raise ValueError("Provide a short summary, never a conversation transcript")
    if level == "confirmed" and not (evidence.strip() or keys):
        raise ValueError("Confirmed facts require an evidence reference")
    if level != "confirmed" and not next_action.strip():
        raise ValueError("Specify the next check for an inference or unresolved question")
    with database(write=True) as db:
        for key in keys:
            item = registry.inspect(db, run_id, key)
            if level == "confirmed" and (item["level"] != "confirmed" or not item["valid"]):
                raise ValueError("Confirmed notes require current evidence")
        run = append(db, run_id, revision, client_name(ctx), level, summary, evidence, next_action)
        registry.link(db, run_id, run["revision"], "note", keys)
        return run


def workflow_status(run_id: int, offset: Offset = 0, limit: Limit = 50) -> Result:
    """Inspect effective task status, report coverage, and a page of cases with stable IDs."""
    with database() as db:
        return view(db, run_id, offset, limit)


def workflow_import_report(ctx: Context, run_id: int, revision: int, report_dir: str) -> Result:
    """Import failed, blocked and unknown cases once into a new report task under DEBUGLOOP_DATA_ROOT."""
    with database(write=True) as db:
        return tasks.import_report(db, checked(db, run_id, revision), report_dir, client_name(ctx))


def workflow_assign_cases(
    ctx: Context,
    run_id: int,
    revision: int,
    owner_id: int,
    case_ids_json: str,
    child_revisions_json: str,
    reassign: bool = False,
) -> Result:
    """Assign report case IDs [1,2] to owner_id. Supply affected child revisions {"2":1}; set reassign to move."""
    with database(write=True) as db:
        return tasks.assign(
            db,
            checked(db, run_id, revision),
            owner_id,
            tasks.ids(case_ids_json),
            tasks.revisions(child_revisions_json),
            client_name(ctx),
            reassign,
        )


def workflow_guide(run_id: int, stage: str = "") -> Result:
    """Return the provider's stage contract and an example payload. Replace sample IDs and targets."""
    with database() as db:
        run = get_run(db, run_id)
        if run["kind"] == "report":
            return {
                "steps": [
                    "workflow_import_report",
                    "workflow_create",
                    "workflow_assign_cases",
                    "workflow_status",
                ]
            }
        flow = definition(run)
        return {
            **flow.guide(stage or run["stage"]),
            "rollback_stages": [key for key in engine.history(db, run_id) if key in flow.rollback],
            "assigned_case_ids": tasks.assigned(db, run_id),
        }


def workflow_next(run_id: int) -> Result:
    """Calculate next permitted work, missing inputs and blockers without writing."""
    with database() as db:
        return guidance(db, effective(db, get_run(db, run_id)))


def workflow_advance(
    ctx: Context,
    run_id: int,
    revision: int,
    stage: str,
    payload_json: str,
    source: Literal["manual", "external"] = "manual",
) -> Result:
    """Record completed work for the current stage using workflow_guide. Does not execute external actions."""
    with database(write=True) as db:
        return engine.advance(
            db, checked(db, run_id, revision), client_name(ctx), stage, payload_json, source
        )


def workflow_backtrack(ctx: Context, run_id: int, revision: int, stage: str, reason: str) -> Result:
    """Reopen a recorded stage. Retire downstream records and current permissions while preserving history."""
    with database(write=True) as db:
        return engine.backtrack(db, checked(db, run_id, revision), client_name(ctx), stage, reason)


def workflow_cancel(ctx: Context, run_id: int, revision: int, reason: str) -> Result:
    """Cancel an open task and revoke its scopes. Reassign its cases before closing the parent."""
    with database(write=True) as db:
        return engine.cancel(db, checked(db, run_id, revision), client_name(ctx), reason)


def evidence_register(
    ctx: Context,
    run_id: int,
    revision: int,
    kind: str,
    location: str,
    level: Level,
    stage: str = "",
    case_ids_json: str = "[]",
    snapshot: bool = False,
    first_line: Offset = 0,
    last_line: Offset = 0,
    source_sha: str = "",
    serial: str = "",
    product: str = "",
) -> Result:
    """Index sanitized evidence under the data root. Snapshots are optional. HTTP(S) links are reference only."""
    with database(write=True) as db:
        return registry.register(
            db,
            checked(db, run_id, revision),
            client_name(ctx),
            kind,
            location,
            level,
            stage,
            tasks.ids(case_ids_json),
            snapshot,
            first_line,
            last_line,
            source_sha,
            serial,
            product,
        )


def evidence_list(run_id: int, stage: str = "", limit: Limit = 20, offset: Offset = 0) -> Result:
    """List indexed evidence and its current integrity for one task, optionally by stage."""
    with database() as db:
        get_run(db, run_id)
        rows = db.execute(
            """SELECT id FROM evidence WHERE run_id=? AND (?='' OR stage=?)
                           ORDER BY id LIMIT ? OFFSET ?""",
            (run_id, stage, stage, limit, offset),
        )
        return {"evidence": [registry.inspect(db, run_id, row[0]) for row in rows]}


def evidence_validate(run_id: int, evidence_id: int) -> Result:
    """Recheck a local file digest and optional snapshot. Links are not fetched."""
    with database() as db:
        return registry.inspect(db, run_id, evidence_id)


def authorization_grant(ctx: Context, revisions_json: str, scope_json: str) -> Result:
    """Record explicit user intent for run revisions {"2":3}. Scope includes workspace, actions, branch or device targets."""
    with database(write=True) as db:
        return authorization.grant(
            db,
            tasks.revisions(revisions_json),
            client_name(ctx),
            authorization.Scope.model_validate_json(scope_json),
        )


def authorization_check(run_id: int, scope_json: str) -> Result:
    """Dry-run one action with the exact granted targets. Checks scope, current stage and evidence."""
    with database() as db:
        return authorization.check(
            db, get_run(db, run_id), authorization.Scope.model_validate_json(scope_json)
        )


def authorization_revoke(
    ctx: Context, authorization_id: int, revisions_json: str, reason: str
) -> Result:
    """Revoke a grant for exactly the selected run ID to revision map, atomically."""
    with database(write=True) as db:
        return authorization.revoke(
            db, authorization_id, tasks.revisions(revisions_json), client_name(ctx), reason
        )


TOOLS = [
    Tool(workflow_create, writes=True),
    Tool(workflow_list),
    Tool(workflow_resume),
    Tool(workflow_note, writes=True),
    Tool(workflow_status),
    Tool(workflow_import_report, writes=True),
    Tool(workflow_assign_cases, writes=True),
    Tool(workflow_guide),
    Tool(workflow_next),
    Tool(workflow_advance, writes=True),
    Tool(workflow_backtrack, writes=True),
    Tool(workflow_cancel, writes=True),
    Tool(evidence_register, writes=True),
    Tool(evidence_list),
    Tool(evidence_validate),
    Tool(authorization_grant, writes=True),
    Tool(authorization_check),
    Tool(authorization_revoke, writes=True),
]


def main() -> None:
    serve("debugloop-workflow", TOOLS)
