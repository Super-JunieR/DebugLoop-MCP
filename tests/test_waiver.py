import asyncio
import json
import zipfile
from pathlib import Path

import pytest
from debugloop_analysis import waiver_prepare, waiver_validate
from debugloop_core import evidence
from docx import Document
from test_stdio import call, connect

META = json.dumps({"device": "board", "version": "6.1", "environment": "lab", "report": "report-1"})
ARGS = {
    "cause": "Incorrect test fixture",
    "justification": "Review fixture before retest",
    "metadata_json": META,
}


def refs(*keys):
    return json.dumps({key: {"path": "Check.ets", "line": 1} for key in keys})


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setenv("DEBUGLOOP_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("DEBUGLOOP_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "result").mkdir()
    (tmp_path / "result/Example.xml").write_text("""<testsuites>
        <testsuite name="Display"><testcase name="Rotate" result="false" message="expected 2, actual 1"/></testsuite>
        <testsuite name="Input"><testcase name="Touch" result="false"/></testsuite>
    </testsuites>""")
    logs = tmp_path / "log/Example"
    logs.mkdir(parents=True)
    (logs / "hilog.log").write_text("Rotate failed token=hidden\nTouch failed\n")
    (tmp_path / "Check.ets").write_text("expect(2) // https://private.example.org/test\n")
    return tmp_path


def prepare(**kwargs):
    args = (
        ARGS
        | {"report_dir": ".", "case_ids_json": "[1,2]", "source_refs_json": refs(1, 2)}
        | kwargs
    )
    return waiver_prepare(None, **args)


def test_suite_archives_and_redaction(sample):
    draft = prepare()
    assert draft["review_required"] and not draft["submitted"]
    assert "waiver_payload" not in draft
    assert draft["validation"] == {
        "valid": True,
        "complete": True,
        "suites": 2,
        "cases": 2,
        "missing": [],
    }
    records = json.loads(Path(draft["records"]).read_text())
    for row, archive in zip(records, draft["attachments"], strict=True):
        suite = row["testsuite"]
        with zipfile.ZipFile(archive) as z:
            assert z.namelist() == row["members"]
            assert (
                z.read(f"{suite}.txt").decode().split("3. 申请豁免理由\n")[1].strip()
                == row["waiverReason"]
                == ARGS["justification"]
            )
            excerpt = z.read(f"evidence/{suite}-report.txt").decode()
            assert "hidden" not in excerpt and "private.example" not in excerpt
            assert "[redacted]" in excerpt
            shots = [p for p in z.namelist() if p.endswith(".png")]
            assert len(shots) == 2 and all(
                p.startswith(f"screenshots/Example-{suite}-") for p in shots
            )
    folder = Path(archive).parent
    doc = Document(folder / "Example-豁免说明.docx")
    assert len(doc.inline_shapes) == 4
    assert {p.text for p in doc.paragraphs} >= {"套件分析 · Display", "套件分析 · Input"}
    assert waiver_validate(draft["draft_dir"]) == draft["validation"]
    (folder / "Display.txt").write_text("tamper")
    assert not waiver_validate(draft["draft_dir"])["valid"]


def test_incomplete_draft(sample):
    (sample / "log/Example/hilog.log").unlink()
    draft = prepare(metadata_json="{}", source_refs_json="{}")
    check = waiver_validate(draft["draft_dir"])
    assert check["valid"] and not check["complete"]
    assert set(check["missing"]) >= {"device", "report", "case 1: log", "case 2: code"}
    manifest = Path(draft["draft_dir"]) / "manifest.json"
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) | {"missing": []}))
    assert not waiver_validate(draft["draft_dir"])["valid"]


def test_zip_and_symlink_rejected(sample):
    draft = prepare()
    folder = Path(draft["draft_dir"])
    archive = Path(draft["attachments"][0])
    with zipfile.ZipFile(archive, "a") as z:
        z.writestr("../unexpected", "extra")
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_text())
    data["files"][str(archive.relative_to(folder))] = evidence.digest(archive)
    manifest.write_text(json.dumps(data))
    assert "attachment" in waiver_validate(str(folder))["error"]
    (folder / "link").symlink_to(sample / "Check.ets")
    assert "Symlink" in waiver_validate(str(folder))["error"]


@pytest.mark.parametrize("value", ["../outside", "credentials.py", "Check.ets"])
def test_bad_source(sample, value):
    (sample / "credentials.py").write_text("synthetic")
    with pytest.raises((ValueError, FileNotFoundError)):
        prepare(
            source_refs_json=json.dumps(
                {1: {"path": value, "line": 3 if value == "Check.ets" else 1}}
            )
        )
    assert not list((sample / "debugloop-drafts").iterdir())


@pytest.mark.parametrize("name", ["Example", "Display", "Rotate"])
def test_invalid_identity(sample, name):
    xml = sample / "result/Example.xml"
    xml.write_text(
        xml.read_text()
        .replace("<testsuite name=", '<testsuite modulename="Example" name=')
        .replace(name, "../unsafe")
    )
    with pytest.raises(ValueError, match="safe module"):
        prepare()


def test_selection(sample):
    for ids in ("[]", "[3]", "[1,1]"):
        with pytest.raises(ValueError):
            prepare(case_ids_json=ids)
    with pytest.raises(ValueError, match="Unknown case"):
        prepare(source_refs_json=refs(99))


@pytest.mark.parametrize("classification", ["test", "product"])
def test_waiver_workflow(sample, classification):
    async def check():
        async with connect("mcp", sample) as client:
            await call(
                client, "workflow_create", title="Report", workspace=str(sample), kind="report"
            )
            await call(client, "workflow_import_report", run_id=1, revision=1, report_dir=".")
            await call(
                client,
                "workflow_create",
                title="Fixture",
                workspace=str(sample),
                parent_id=1,
                parent_revision=2,
            )
            await call(
                client,
                "workflow_assign_cases",
                run_id=1,
                revision=3,
                owner_id=2,
                case_ids_json="[1,2]",
                child_revisions_json='{"2":1}',
            )
            triage = await call(client, "report_triage", run_id=2)
            assert triage["total"] == 2
            indexed = await call(client, "evidence_collect", run_id=2, revision=2)
            payload = {
                "classification": classification,
                "conclusion": "Review fixture",
                "evidence_ids": [e["id"] for e in indexed["evidence"]],
            }
            run = await call(
                client,
                "workflow_advance",
                run_id=2,
                revision=indexed["run"]["revision"],
                stage="triage",
                payload_json=json.dumps(payload),
            )
            args = ARGS | {"run_id": 2, "revision": run["revision"], "source_refs_json": refs(1, 2)}
            if classification == "product":
                assert (await client.call_tool("waiver_prepare", args)).isError
                assert not (sample / "debugloop-drafts").exists()
                return
            assert (
                await client.call_tool("waiver_prepare", args | {"case_ids_json": "[1]"})
            ).isError
            partial = await call(client, "waiver_prepare", **(args | {"source_refs_json": "{}"}))
            assert not partial["validation"]["complete"] and "waiver_payload" not in partial
            draft = await call(client, "waiver_prepare", **args)
            assert draft["run"]["stage"] == "waiver"
            assert (await client.call_tool("waiver_prepare", args)).isError
            assert len(list((sample / "debugloop-drafts").iterdir())) == 2
            validation = await call(client, "waiver_validate", draft_dir=draft["draft_dir"])
            assert validation["complete"]
            done = await call(
                client,
                "workflow_advance",
                run_id=2,
                revision=draft["run"]["revision"],
                stage="waiver",
                payload_json=json.dumps(draft["waiver_payload"]),
            )
            assert done["outcome"] == "waiver_ready"
            parent = (await call(client, "workflow_status", run_id=1))["run"]
            assert parent["outcome"] == "waiver_ready" and parent["coverage"]["passed"] == 0
            Path(draft["attachments"][0]).unlink()
            assert (await call(client, "workflow_status", run_id=1))["run"]["coverage"][
                "remaining"
            ] == 2

    asyncio.run(check())


def test_revision_change_during_render(sample, monkeypatch):
    from debugloop_analysis import waiver
    from debugloop_analysis.triage import baseline

    calls = 0

    def changed(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("Stale revision")

    monkeypatch.setattr(waiver, "check_issue", changed)
    monkeypatch.setattr(waiver, "baseline", lambda *args: baseline(".", "openharmony", 0))

    with pytest.raises(ValueError, match="Stale revision"):
        prepare(run_id=2, revision=1, report_dir="")
    assert not list((sample / "debugloop-drafts").iterdir())
