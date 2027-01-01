from pathlib import Path
from typing import Annotated, Literal

from debugloop_core import Tool, argument, serve
from debugloop_core.state import append, database, get_run
from mcp.server.fastmcp import Context


def client_name(ctx: Context) -> str:
    params = ctx.session.client_params
    return params.clientInfo.name[:100] if params else "unknown"


def workflow_create(
    ctx: Context,
    title: Annotated[str, argument(max_length=240)],
    workspace: str,
    platform: str = "openharmony",
) -> dict[str, object]:
    """Create a local investigation. Use a short issue title and an absolute source workspace path."""
    path = Path(workspace).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Workspace must be an existing absolute directory")
    if not title.strip() or not platform.strip():
        raise ValueError("Title and platform are required")
    with database() as db:
        row = db.execute(
            "INSERT INTO runs(title,workspace,platform,created_by) VALUES(?,?,?,?)",
            (title.strip(), str(path.resolve()), platform.strip(), client_name(ctx)),
        )
        return get_run(db, row.lastrowid)


def workflow_list(
    limit: Annotated[int, argument(ge=1, le=100)] = 20, offset: Annotated[int, argument(ge=0)] = 0
) -> dict[str, object]:
    """List recent investigations across clients, newest first."""
    with database() as db:
        rows = db.execute(
            "SELECT * FROM runs ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?", (limit, offset)
        )
        return {"runs": [dict(row) for row in rows]}


def workflow_resume(run_id: int, before_revision: int = 0) -> dict[str, object]:
    """Read the latest 20 notes and current revision. Page backwards with before_revision."""
    with database() as db:
        db.execute("BEGIN")
        run = get_run(db, run_id)
        rows = db.execute(
            """SELECT * FROM notes WHERE run_id=? AND revision<?
                           ORDER BY revision DESC LIMIT 21""",
            (run_id, before_revision or run["revision"] + 1),
        ).fetchall()
        return {
            "run": run,
            "notes": [dict(row) for row in reversed(rows[:20])],
            "next_before_revision": rows[19]["revision"] if len(rows) > 20 else None,
        }


def workflow_note(
    ctx: Context,
    run_id: int,
    revision: int,
    level: Literal["confirmed", "inferred", "unresolved"],
    summary: Annotated[str, argument(max_length=2000)],
    evidence: Annotated[str, argument(max_length=1000)] = "",
    next_action: Annotated[str, argument(max_length=500)] = "",
) -> dict[str, object]:
    """Append a finding at the current revision. Cite evidence for confirmed facts or a next check for open questions."""
    if not summary.strip():
        raise ValueError("Provide a short summary, never a conversation transcript")
    if level == "confirmed" and not evidence.strip():
        raise ValueError("Confirmed facts require an evidence reference")
    if level != "confirmed" and not next_action.strip():
        raise ValueError("Specify the next check for an inference or unresolved question")
    with database() as db:
        return append(db, run_id, revision, client_name(ctx), level, summary, evidence, next_action)


TOOLS = [
    Tool(workflow_create, writes=True),
    Tool(workflow_list),
    Tool(workflow_resume),
    Tool(workflow_note, writes=True),
]


def main() -> None:
    serve("debugloop-workflow", TOOLS)
