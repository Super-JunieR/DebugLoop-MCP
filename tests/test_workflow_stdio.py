"""End-to-end evidence, grouping and revision guards via two independent servers."""

import asyncio
import json

from test_stdio import call, connect


def test_report_lifecycle(tmp_path):
    rows = "".join(f'<testcase name="c{i}" result="false"/>' for i in range(12))
    (tmp_path / "summary_report.xml").write_text(f"<testsuite>{rows}</testsuite>")

    async def exercise():
        async with (
            connect("workflow", tmp_path, "dsh") as first,
            connect("mcp", tmp_path, "codex") as second,
        ):
            parent = await call(
                first, "workflow_create", title="ACTS", workspace=str(tmp_path), kind="report"
            )
            imported = await call(
                first, "workflow_import_report", run_id=parent["id"], revision=1, report_dir="."
            )
            assert imported["exceptions"] == 12
            report_id = parent["id"]

            async def report():
                return (await call(second, "workflow_status", run_id=report_id))["run"]

            async def denied(tool, **args):
                result = await first.call_tool(tool, args)
                assert result.isError, result.content

            async def complete(**override):
                stage = run["stage"]
                guide = await call(second, "workflow_guide", run_id=key)
                name = f"{key}-{stage}-{run['revision']}.log"
                (tmp_path / name).write_text(f"fixture {stage} {key}")
                item = await call(
                    second,
                    "evidence_register",
                    run_id=key,
                    revision=run["revision"],
                    kind="log",
                    location=name,
                    level="confirmed",
                    case_ids_json=json.dumps(case_ids),
                )
                payload = guide["example"] | override | {"evidence_ids": [item["evidence"]["id"]]}
                return await call(
                    first,
                    "workflow_advance",
                    run_id=key,
                    revision=item["run"]["revision"],
                    stage=stage,
                    payload_json=json.dumps(payload),
                    source="external",
                )

            for group, case_ids in enumerate([list(range(1, 6)), [6, 7, 8], [9, 10, 11, 12]]):
                parent = await report()
                assert parent["coverage"]["unassigned"] > 0
                assert parent["status"] != "completed"
                child = await call(
                    first,
                    "workflow_create",
                    workspace=str(tmp_path),
                    title=f"group {group}",
                    parent_id=report_id,
                    parent_revision=parent["revision"],
                )
                key = child["id"]
                result = await call(
                    first,
                    "workflow_assign_cases",
                    run_id=report_id,
                    revision=child["parent_revision"],
                    owner_id=key,
                    case_ids_json=json.dumps(case_ids),
                    child_revisions_json=json.dumps({key: 1}),
                )
                run = result["children"][0]
                assert run["stage"] == "triage"
                assert (await call(second, "workflow_next", run_id=key))[
                    "next_tool"
                ] == "evidence_register"
                await denied(
                    "workflow_advance",
                    run_id=key,
                    revision=run["revision"],
                    stage="ota",
                    payload_json="{}",
                )
                await denied(
                    "workflow_advance",
                    run_id=key,
                    revision=run["revision"],
                    stage="triage",
                    payload_json='{"classification":"product","conclusion":"x","evidence_ids":[]}',
                )

                if group == 2:
                    run = await complete(classification="test")
                    assert run["stage"] == "waiver"
                    run = await complete(case_ids=case_ids, cases=[str(i) for i in case_ids])
                    assert run["outcome"] == "waiver_ready"
                    break
                run = await complete()
                for stage in ("fix", "smoke", "mr", "ci", "ota"):
                    assert run["stage"] == stage
                    run = await complete()
                if group == 0:
                    run = await complete(case_ids=case_ids, total=5)
                else:
                    run = await complete(
                        case_ids=case_ids,
                        result="limited",
                        total=0,
                        smoke_only=True,
                        reason="runner unavailable",
                    )
                    limited = run

            parent = await report()
            assert parent["status"] == "completed" and parent["outcome"] == "limited"
            assert [parent["coverage"][k] for k in ("passed", "limited", "waiver_ready")] == [
                5,
                3,
                4,
            ]
            run = await call(
                first,
                "workflow_backtrack",
                run_id=limited["id"],
                revision=limited["revision"],
                stage="regression",
                reason="runner ready",
            )
            assert (await report())["coverage"]["remaining"] == 3
            key = run["id"]
            case_ids = [6, 7, 8]
            run = await complete(case_ids=case_ids, total=3)
            assert (await report())["coverage"]["passed"] == 8
            next(tmp_path.glob("2-ota-*.log")).write_text("changed")
            assert (await report())["coverage"]["remaining"] == 5
            stale = await call(second, "workflow_resume", run_id=2)
            assert stale["run"]["status"] == "blocked"
            assert "ota" in stale["next"]["blockers"][0]

    asyncio.run(exercise())


def test_standalone_and_permissions(tmp_path):
    async def exercise():
        async with connect("workflow", tmp_path) as client:
            run = await call(client, "workflow_create", title="Single", workspace=str(tmp_path))
            key = run["id"]
            run = await call(
                client,
                "workflow_advance",
                run_id=key,
                revision=1,
                stage="report",
                payload_json='{"description":"display"}',
            )
            (tmp_path / "trace.log").write_text("failed")
            indexed = await call(
                client,
                "evidence_register",
                run_id=key,
                revision=run["revision"],
                kind="log",
                location="trace.log",
                level="confirmed",
                snapshot=True,
            )
            (tmp_path / "trace.log").unlink()
            evidence_id = indexed["evidence"]["id"]
            assert (await call(client, "evidence_validate", run_id=key, evidence_id=evidence_id))[
                "state"
            ] == "snapshot"
            assert len((await call(client, "evidence_list", run_id=key))["evidence"]) == 1
            run = await call(
                client,
                "workflow_note",
                run_id=key,
                revision=indexed["run"]["revision"],
                level="confirmed",
                summary="Evidence",
                evidence_ids_json=json.dumps([evidence_id]),
            )
            run = await call(
                client,
                "workflow_advance",
                run_id=key,
                revision=run["revision"],
                stage="triage",
                payload_json=json.dumps(
                    {
                        "classification": "product",
                        "conclusion": "cause",
                        "evidence_ids": [evidence_id],
                    }
                ),
            )
            scope = json.dumps(
                {"workspace": str(tmp_path), "actions": ["git_commit"], "branch": "fix"}
            )
            result = await call(
                client,
                "authorization_grant",
                revisions_json=json.dumps({key: run["revision"]}),
                scope_json=scope,
            )
            assert (await call(client, "authorization_check", run_id=key, scope_json=scope))[
                "allowed"
            ]
            result = await call(
                client,
                "authorization_revoke",
                authorization_id=result["authorization_id"],
                revisions_json=json.dumps({key: result["runs"][0]["revision"]}),
                reason="Stop",
            )
            assert not (await call(client, "authorization_check", run_id=key, scope_json=scope))[
                "allowed"
            ]
            cancelled = await call(
                client,
                "workflow_cancel",
                run_id=key,
                revision=result["runs"][0]["revision"],
                reason="duplicate",
            )
            assert cancelled["status"] == "cancelled"

    asyncio.run(exercise())
