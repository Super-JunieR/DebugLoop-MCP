"""OpenHarmony issue, repair and waiver paths. External records never execute actions."""

from typing import Annotated, Literal

from debugloop_core.workflow import Artifact, Transition, Workflow
from pydantic import Field, PositiveInt

Text = Annotated[str, Field(min_length=1)]
Sha = Annotated[str, Field(pattern=r"^([a-f0-9]{40}|[a-f0-9]{64})$")]


class Report(Artifact):
    """Describe the issue or report baseline. Report children inherit their assigned cases."""

    description: Text
    evidence_ids: list[PositiveInt] = Field(default_factory=list)


class Triage(Artifact):
    """Classify a confirmed cause or gather more evidence. Tests and fixtures use waiver."""

    classification: Literal["product", "framework", "test", "unresolved"]
    conclusion: Text


class Fix(Artifact):
    """Record the baseline, tested source revision, changed files and rationale."""

    baseline_sha: Sha
    source_sha: Sha
    files: list[Text] = Field(min_length=1)
    summary: Text


class Smoke(Artifact):
    """Record functional checks. Skip only with evidence of no available device."""

    source_sha: Sha
    product: Text
    available: bool
    result: Literal["passed", "failed", "skipped"]
    serial: str = ""
    checks: list[Text] = Field(default_factory=list)
    reason: str = ""


class MR(Artifact):
    """Supply the reviewed merge request and its exact source commit."""

    iid: PositiveInt
    url: Annotated[str, Field(pattern=r"^https?://[^\s/@]+/\S+$")]
    source_branch: Text
    target_branch: Text
    source_sha: Sha


class CI(Artifact):
    """Record a successful gate, matching MR, target, product and immutable package ID."""

    iid: PositiveInt
    pipeline_id: PositiveInt
    build: Text
    source_sha: Sha
    target_branch: Text
    product: Text
    package: Text
    result: Literal["passed"]


class OTA(Artifact):
    """Record a successful upgrade, exact package, device and verified boot version."""

    package: Text
    product: Text
    serial: Text
    version: Text
    result: Literal["passed"]


class Regression(Artifact):
    """Compare the assigned baseline on the upgraded device. limited requires a reason."""

    serial: Text
    product: Text
    version: Text
    scope: Text
    case_ids: list[PositiveInt]
    result: Literal["passed", "failed", "limited"]
    total: Annotated[int, Field(ge=0)]
    failed: Annotated[int, Field(ge=0)]
    smoke_only: bool = False
    reason: str = ""


class Waiver(Artifact):
    """Trace each test-side failure to its explanation and draft materials."""

    case_ids: list[PositiveInt]
    cases: list[Text] = Field(min_length=1)
    cause: Text
    justification: Text
    materials: list[Text] = Field(min_length=1)


def transition(stage, data, records, case_ids):
    if stage == "report":
        return Transition("triage")
    if stage == "triage":
        if data.classification == "unresolved":
            return Transition("triage", status="waiting")
        return Transition("waiver" if data.classification == "test" else "fix")
    if stage == "fix":
        return Transition("smoke")
    if stage in ("mr", "smoke", "ci") and data.source_sha != records["fix"]["source_sha"]:
        raise ValueError("Source SHA changed. Return to fix")
    if stage == "smoke":
        if data.result == "skipped":
            if data.available or not data.reason or data.checks or data.serial:
                raise ValueError("Only skip with offline evidence and a reason")
        elif not data.available or not data.serial or not data.checks:
            raise ValueError("Functional checks and online device required")
        if data.result == "failed":
            return Transition("fix", "failed", "blocked")
        return Transition("mr")
    if stage == "mr":
        return Transition("ci")
    if stage in ("ci", "ota", "regression") and data.product != records["smoke"]["product"]:
        raise ValueError("Product mismatch")
    if stage == "ci":
        mr = records["mr"]
        if data.iid != mr["iid"] or data.target_branch != mr["target_branch"]:
            raise ValueError("Gate does not match MR")
        return Transition("ota")
    if stage == "ota":
        if data.package != records["ci"]["package"]:
            raise ValueError("Package mismatch")
        return Transition("regression")
    if sorted(data.case_ids) != case_ids:
        raise ValueError("Case IDs must exactly cover assigned baseline")
    if stage == "waiver":
        return Transition("done", "waiver_ready", "completed")
    ota = records["ota"]
    if data.serial != ota["serial"] or data.version != ota["version"]:
        raise ValueError("Regression device/version differs from OTA")
    if data.failed > data.total:
        raise ValueError("Invalid regression counts")
    if data.result == "failed":
        return Transition("fix", "failed", "blocked")
    if data.failed or data.smoke_only != (data.result == "limited"):
        raise ValueError("Conflicting regression verdict")
    if data.smoke_only:
        if records["smoke"]["result"] != "passed":
            raise ValueError("Limited closure requires successful smoke verification")
        if not data.reason:
            raise ValueError("Explain limited coverage")
        return Transition("done", "limited", "completed")
    if data.total < max(1, len(case_ids)):
        raise ValueError("Insufficient regression coverage")
    return Transition("done", "passed", "completed")


sha = "b" * 40
examples = {
    "report": {"description": "Display stays black", "evidence_ids": []},
    "triage": {"classification": "framework", "conclusion": "Display initialization failed"},
    "fix": {
        "baseline_sha": "a" * 40,
        "source_sha": sha,
        "files": ["display.cpp"],
        "summary": "Check status",
    },
    "smoke": {
        "source_sha": sha,
        "product": "board",
        "available": True,
        "result": "passed",
        "serial": "board1",
        "checks": ["Toggle display and capture next frame"],
    },
    "mr": {
        "iid": 7,
        "url": "https://git.example.org/group/repo/-/merge_requests/7",
        "source_branch": "fix",
        "target_branch": "main",
        "source_sha": sha,
    },
    "ci": {
        "iid": 7,
        "pipeline_id": 8,
        "build": "9",
        "source_sha": sha,
        "target_branch": "main",
        "product": "board",
        "package": "ota-9",
        "result": "passed",
    },
    "ota": {
        "product": "board",
        "serial": "board2",
        "version": "build9",
        "package": "ota-9",
        "result": "passed",
    },
    "regression": {
        "product": "board",
        "serial": "board2",
        "version": "build9",
        "scope": "Display",
        "case_ids": [],
        "result": "passed",
        "total": 1,
        "failed": 0,
    },
    "waiver": {
        "case_ids": [],
        "cases": ["Display#rotation"],
        "cause": "Incorrect fixture",
        "justification": "Fixture requires another panel",
        "materials": ["draft.zip"],
    },
}
definition = Workflow(
    models={
        "report": Report,
        "triage": Triage,
        "fix": Fix,
        "smoke": Smoke,
        "mr": MR,
        "ci": CI,
        "ota": OTA,
        "regression": Regression,
        "waiver": Waiver,
    },
    examples={k: {"evidence_ids": [1], **v} for k, v in examples.items()},
    transition=transition,
    rollback=("report", "triage", "fix", "smoke", "mr", "ci", "ota", "regression", "waiver"),
    actions={
        "fix": ("git_commit",),
        "mr": ("git_commit", "git_push", "mr_create", "mr_update", "evidence_publish"),
        "smoke": ("device_write",),
        "ota": ("device_write", "ota_upgrade"),
        "regression": ("regression_run", "evidence_publish"),
        "waiver": ("evidence_publish",),
    },
)
