"""Declarative scope checks only. Client-reported intent is not proof of user identity."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .state import bump, checked
from .workflow import definition
from .workflow.engine import blockers, history, writable

Action = Literal[
    "git_commit",
    "git_push",
    "mr_create",
    "mr_update",
    "evidence_publish",
    "device_write",
    "ota_upgrade",
    "regression_run",
]
DEVICE = {"device_write", "ota_upgrade", "regression_run"}


class Scope(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )
    workspace: Annotated[str, Field(min_length=1)]
    actions: list[Action] = Field(min_length=1)
    branch: str = ""
    target_branch: str = ""
    product: str = ""
    serial: str = ""

    @model_validator(mode="after")
    def validate_targets(self):
        if set(self.actions) & DEVICE and not (self.serial and self.product):
            raise ValueError("Device actions require serial and product")
        if set(self.actions) - DEVICE and not self.branch:
            raise ValueError("Repository actions require branch")
        if (
            set(self.actions) & {"mr_create", "mr_update", "evidence_publish"}
            and not self.target_branch
        ):
            raise ValueError("Specify the target branch")
        if any(
            "*" in value
            for value in (
                self.workspace,
                self.branch,
                self.target_branch,
                self.serial,
                self.product,
            )
        ):
            raise ValueError("Wildcard targets are not accepted")
        return self


def grants(db, run_id):
    return [
        {"id": r["id"], "scope": json.loads(r["scope"]), "client": r["client"]}
        for r in db.execute(
            """SELECT a.* FROM authorizations a JOIN authorization_runs ar ON ar.authorization_id=a.id
        WHERE ar.run_id=? AND ar.revoked_reason IS NULL ORDER BY a.id""",
            (run_id,),
        )
    ]


def matches(scope, records):
    mr = records.get("mr", {})
    return all(
        not scope.get(k) or not value or scope[k] == value
        for k, value in (
            ("branch", mr.get("source_branch")),
            ("target_branch", mr.get("target_branch")),
            ("product", records.get("smoke", {}).get("product")),
            ("serial", records.get("ota", {}).get("serial")),
        )
    )


def grant(db, expected, client, scope):
    runs = [checked(db, key, rev) for key, rev in expected.items()]
    if len(runs) > 1 and (not runs[0]["parent_id"] or len({r["parent_id"] for r in runs}) != 1):
        raise ValueError("Batch grants must select siblings of a single report")
    for run in runs:
        writable(run)
        if run["status"] == "completed" or scope.workspace != run["workspace"]:
            raise ValueError("Closed run or workspace mismatch")
        if not matches(scope.model_dump(), history(db, run["id"])):
            raise ValueError("Targets conflict with existing stage records")
    key = db.execute(
        "INSERT INTO authorizations(scope,client) VALUES(?,?)", (scope.model_dump_json(), client)
    ).lastrowid
    db.executemany(
        "INSERT INTO authorization_runs(authorization_id,run_id) VALUES(?,?)",
        [(key, k) for k in expected],
    )
    return {
        "authorization_id": key,
        "runs": [bump(db, r, client, "grant", authorization_id=key) for r in runs],
    }


def revoke(db, key, expected, client, reason):
    runs = [checked(db, k, rev) for k, rev in expected.items()]
    if not reason.strip():
        raise ValueError("Provide a revocation reason")
    for run in runs:
        if not any(g["id"] == key for g in grants(db, run["id"])):
            raise ValueError("No active grant for the selected run")
    db.executemany(
        """UPDATE authorization_runs SET revoked_reason=? WHERE authorization_id=? AND run_id=?""",
        [(reason, key, k) for k in expected],
    )
    return {
        "runs": [bump(db, r, client, "revoke", authorization_id=key, reason=reason) for r in runs]
    }


def check(db, run, request):
    if len(request.actions) != 1:
        raise ValueError("Check a single action")
    action = request.actions[0]
    reasons = blockers(db, run)
    if action not in definition(run).actions.get(run["stage"], ()):
        reasons.append("wrong_stage")
    if run["kind"] == "report" or run["status"] in ("completed", "cancelled"):
        reasons.append("inactive")
    scope = request.model_dump(exclude={"actions"})
    for item in grants(db, run["id"]):
        stored = item["scope"]
        if (
            action in stored["actions"]
            and all(stored[k] == v for k, v in scope.items())
            and matches(stored, history(db, run["id"]))
        ):
            return {"allowed": not reasons, "authorization_id": item["id"], "reasons": reasons}
    return {"allowed": False, "reasons": [*reasons, "missing_or_out_of_scope"]}
