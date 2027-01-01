"""Report baselines and transactional assignment of individual exception occurrences."""

from collections import Counter

from pydantic import PositiveInt, TypeAdapter

from .analyzers import analyzer, data_path
from .state import bump, checked, event, get_run


def ids(raw: str):
    values = TypeAdapter(list[PositiveInt]).validate_json(raw, strict=True)
    if len(values) != len(set(values)):
        raise ValueError("Duplicate IDs")
    return values


def revisions(raw: str):
    entries = TypeAdapter(dict[str, PositiveInt]).validate_json(raw, strict=True)
    if not entries or any(not key.isdecimal() or str(int(key)) != key for key in entries):
        raise ValueError("Provide a nonempty run ID to revision map")
    return {int(key): rev for key, rev in entries.items()}


def create(db, title, workspace, platform, workflow, kind, parent_id, parent_revision, client):
    parent = None
    if parent_id:
        parent = checked(db, parent_id, parent_revision)
        if (
            parent["kind"] != "report"
            or not parent["report_dir"]
            or parent["status"] in ("completed", "cancelled")
        ):
            raise ValueError("Select an imported, open report")
        if (
            workspace != parent["workspace"]
            or platform != parent["platform"]
            or (workflow and workflow != parent["workflow"])
        ):
            raise ValueError(
                "Child and parent must share the same workspace, platform and workflow"
            )
        kind, workflow = "issue", parent["workflow"]
    elif kind == "issue":
        raise ValueError("An issue requires a report parent")
    row = db.execute(
        """INSERT INTO runs(title,workspace,platform,workflow,kind,parent_id,created_by,stage)
                      VALUES(?,?,?,?,?,?,?,?)""",
        (
            title,
            workspace,
            platform,
            workflow or platform,
            kind,
            parent_id or None,
            client,
            "triage" if parent else "report",
        ),
    )
    run = get_run(db, row.lastrowid)
    event(db, run, client, "create")
    if parent:
        run["parent_revision"] = bump(db, parent, client, "child_created", child_id=run["id"])[
            "revision"
        ]
    return run


def import_report(db, run, report_dir, client):
    if run["kind"] != "report" or run["report_dir"] or run["status"] != "pending":
        raise ValueError("Import once into a new report task")
    directory = data_path(report_dir)
    count = 0
    for case in analyzer(run["platform"]).cases(directory):
        if case.status not in ("failed", "blocked", "unknown"):
            continue
        db.execute(
            """INSERT INTO cases(report_id,module,suite,name,status,reason,source)
                      VALUES(?,?,?,?,?,?,?)""",
            (run["id"], case.module, case.suite, case.name, case.status, case.reason, case.source),
        )
        count += 1
    db.execute(
        "UPDATE runs SET report_dir=?,status='running',stage='triage' WHERE id=?",
        (str(directory), run["id"]),
    )
    return {"run": bump(db, run, client, "import", exceptions=count), "exceptions": count}


def assigned(db, run_id):
    return [
        r[0] for r in db.execute("SELECT id FROM cases WHERE owner_id=? ORDER BY id", (run_id,))
    ]


def assign(db, parent, owner_id, case_ids, expected, client, move):
    if parent["kind"] != "report" or not case_ids or parent["status"] == "cancelled":
        raise ValueError("Select cases from an active report")
    changes = []
    affected = {owner_id}
    for case_id in case_ids:
        row = db.execute(
            "SELECT owner_id FROM cases WHERE report_id=? AND id=?", (parent["id"], case_id)
        ).fetchone()
        if not row:
            raise ValueError("Unknown case in this report")
        old = row[0]
        if old == owner_id or (old and not move):
            raise ValueError("Case already assigned. Use explicit reassignment to change owners.")
        if old:
            affected.add(old)
        changes.append((case_id, old, owner_id, client))
    if affected != set(expected):
        raise ValueError("Supply revisions of exactly the affected children")
    children = [checked(db, key, expected[key]) for key in sorted(affected)]
    for child in children:
        if child["parent_id"] != parent["id"] or (
            child["id"] == owner_id and child["status"] == "cancelled"
        ):
            raise ValueError("Invalid child for this report")
    db.executemany(
        "INSERT INTO case_assignments(case_id,previous_id,owner_id,client) VALUES(?,?,?,?)", changes
    )
    db.executemany("UPDATE cases SET owner_id=? WHERE id=?", [(owner_id, c) for c in case_ids])
    updated = []
    for child in children:
        # Any changed baseline invalidates results, including a previous closure.
        if child["status"] != "cancelled":
            reset_child(db, child["id"])
        updated.append(bump(db, child, client, "regroup", case_ids=case_ids))
    return {
        "run": bump(db, parent, client, "assign", case_ids=case_ids, owner_id=owner_id),
        "children": updated,
    }


def reset_child(db, child_id):
    db.execute("UPDATE stage_records SET active=0 WHERE run_id=?", (child_id,))
    db.execute(
        "UPDATE runs SET stage='triage',status='pending',outcome=NULL WHERE id=?", (child_id,)
    )
    db.execute(
        "UPDATE authorization_runs SET revoked_reason='cases_changed' WHERE run_id=? AND revoked_reason IS NULL",
        (child_id,),
    )


def aggregate(db, run, children):
    counts = Counter()
    for row in db.execute(
        "SELECT owner_id,count(*) AS n FROM cases WHERE report_id=? GROUP BY owner_id", (run["id"],)
    ):
        counts[row["owner_id"]] = row["n"]
    total = sum(counts.values())
    results = Counter()
    pending = []
    for child in children:
        n = counts[child["id"]]
        if child["status"] == "completed" and n:
            results[child["outcome"]] += n
        elif n or child["status"] != "cancelled":
            pending.append(child["id"])
    processed = sum(results.values())
    closed = run["report_dir"] and not pending and not counts[None] and processed == total
    if run["status"] != "cancelled" and closed:
        # Mixed reports retain each outcome in the roll-up and never imply all cases passed.
        outcome = (
            "limited"
            if results["limited"]
            else "waiver_ready"
            if results["waiver_ready"]
            else "passed"
            if total
            else None
        )
        run.update(stage="done", status="completed", outcome=outcome)
    return {
        "total": total,
        "assigned": total - counts[None],
        "unassigned": counts[None],
        "processed": processed,
        "remaining": total - processed,
        "pending_children": pending,
        **{k: results[k] for k in ("passed", "limited", "waiver_ready")},
    }
