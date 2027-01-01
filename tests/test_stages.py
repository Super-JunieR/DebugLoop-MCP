import pytest
from debugloop_core.workflow import definitions
from debugloop_openharmony.workflow import definition as flow


def step(stage, records, **fields):
    item = flow.models[stage].model_validate({**flow.examples[stage], **fields})
    next_step = flow.transition(stage, item, records, [])
    records[stage] = item.model_dump()
    return next_step


def test_paths():
    assert definitions()["openharmony"] is flow
    records = {}
    for stage in ("report", "triage", "fix", "smoke", "mr", "ci", "ota", "regression"):
        assert flow.guide(stage)["schema"]
        target = step(stage, records)
    assert target.outcome == "passed"
    assert step("regression", records, result="failed", failed=1).stage == "fix"
    assert (
        step(
            "regression", records, result="limited", smoke_only=True, reason="no runner", total=0
        ).outcome
        == "limited"
    )
    assert step("triage", {}, classification="test").stage == "waiver"
    assert step("waiver", {}).outcome == "waiver_ready"
    assert step("triage", {}, classification="unresolved").status == "waiting"


@pytest.mark.parametrize(
    "stage,fields",
    [
        ("smoke", {"result": "skipped", "available": True, "reason": "skip"}),
        ("smoke", {"checks": []}),
        ("mr", {"source_sha": "c" * 40}),
        ("ci", {"product": "wrong"}),
        ("ci", {"iid": 1}),
        ("ota", {"package": "wrong"}),
        ("regression", {"serial": "wrong"}),
        ("regression", {"total": 0}),
        ("regression", {"failed": 1}),
        ("regression", {"case_ids": [1]}),
        ("regression", {"result": "limited", "smoke_only": True}),
    ],
)
def test_reject(stage, fields):
    with pytest.raises(ValueError):
        step(stage, dict(flow.examples), **fields)
