import gzip
from types import SimpleNamespace

import pytest
from debugloop_analysis import evidence_collect, log_extract, report_analyze, report_triage
from debugloop_core import tasks
from debugloop_core.state import database, get_run


@pytest.fixture
def trace(tmp_path, monkeypatch):
    monkeypatch.setenv("DEBUGLOOP_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("DEBUGLOOP_STATE_DIR", str(tmp_path / "state"))
    logs = tmp_path / "log" / "Demo" / "hilog_session"
    logs.mkdir(parents=True)
    (tmp_path / "result").mkdir()
    (tmp_path / "result/Demo.xml").write_text("""<testsuite name="Display">
        <testcase name="disabled" status="disable" result="false"/>
        <testcase name="Rotate" status="run" result="false"><failure message="Expected 2, actual 1"/></testcase>
        <testcase name="Missing" status="blocked"/>
        <testcase name="Common" result="false"/>
        <testcase name="Common" classname="Other" result="true"/>
    </testsuite>""")
    with gzip.open(logs / "hilog.gz", "wt") as f:
        f.write('RotateAgain\n{"itName":"Rotate"}\n23:59:55 Rotate failed\n00:00:01 Common\n')
    (tmp_path / "log" / "Other").mkdir()
    (tmp_path / "log" / "Other" / "hilog.log").write_text("Missing")
    return tmp_path


def test_matching(trace):
    assert report_analyze(".")["counts"] == {"failed": 2, "passed": 1, "blocked": 1, "skipped": 1}
    a, b, c = report_triage(".")["cases"]
    assert a["signal"] == "assertion" and a["matches"][0]["hit"] == 3
    assert a["root_cause"] == "unresolved"
    assert b["correlation"] == "not_found" and c["correlation"] == "ambiguous"
    assert report_triage(".", limit=1, offset=1)["next_offset"] == 2
    with pytest.raises(ValueError):
        report_triage(".", case_ids_json="[999]")
    assert not log_extract(
        "log/Demo/hilog_session/hilog.gz", "Rotate", start_time="10:00:00", end_time="22:00:00"
    )["lines"]
    assert (
        log_extract(
            "log/Demo/hilog_session/hilog.gz",
            "Rotate",
            context=0,
            start_time="23:00:00",
            end_time="01:00:00",
        )["lines"][0]["line"]
        == 3
    )


def test_collection(trace):
    with database(write=True) as db:
        parent = tasks.create(db, "Test", str(trace), "openharmony", "", "report", 0, 0, "test")
        tasks.import_report(db, parent, ".", "test")
        tasks.create(db, "Issue", str(trace), "openharmony", "", "issue", 1, 2, "test")
        tasks.assign(db, get_run(db, 1), 2, [1, 2], {2: 1}, "test", False)
    ctx = SimpleNamespace(
        session=SimpleNamespace(
            client_params=SimpleNamespace(clientInfo=SimpleNamespace(name="test"))
        )
    )
    result = evidence_collect(ctx, 2, 2)
    assert result["run"]["stage"] == "triage" and result["unmatched"] == [2]
    assert result["evidence"][1]["case_ids"] == [1]
    assert result["evidence"][1]["last_line"] == 4
    with pytest.raises(ValueError, match="Stale"):
        evidence_collect(ctx, 2, 2)
    (trace / "result/Demo.xml").write_text("<testsuite/>")
    with pytest.raises(ValueError, match="baseline"):
        report_triage(run_id=2)


def test_xdevice_blocked_marker_and_padding(trace):
    (trace / "result/Demo.xml").write_text("""<testsuite name="A">
      <testcase name="a" status="disable" result="false" message="error_msg: mark blocked"/>
      <testcase name="b" status="disable" result="false"/>
      <testcase name="c" status="run" result="true "/>
      <testcase name="d" status="run" result="false "/>
    </testsuite>""")
    assert report_analyze(".")["counts"] == {"blocked": 1, "skipped": 1, "passed": 1, "failed": 1}
    assert [c["name"] for c in report_triage(".")["cases"]] == ["a", "d"]


def test_prioritize_failure(trace):
    (trace / "log/Demo/module_run.log").write_text("Missing started\nMissing failed\n")
    hit = report_triage(".", case_ids_json="[2]")["cases"][0]["matches"][0]
    assert hit["hit"] == 2 and hit["failure_hint"]


def test_snapshot_batch_rollback(trace):
    with database(write=True) as db:
        parent = tasks.create(db, "Test", str(trace), "openharmony", "", "report", 0, 0, "test")
        tasks.import_report(db, parent, ".", "test")
        tasks.create(db, "Issue", str(trace), "openharmony", "", "issue", 1, 2, "test")
        tasks.assign(db, get_run(db, 1), 2, [1], {2: 1}, "test", False)
    with gzip.open(trace / "log/Demo/hilog_session/hilog.gz", "wt") as f:
        f.write("Rotate failed password=synthetic")
    ctx = SimpleNamespace(
        session=SimpleNamespace(
            client_params=SimpleNamespace(clientInfo=SimpleNamespace(name="test"))
        )
    )
    with pytest.raises(ValueError, match="credentials"):
        evidence_collect(ctx, 2, 2, snapshot=True)
    with database() as db:
        assert get_run(db, 2)["revision"] == 2
        assert not db.execute("SELECT * FROM evidence").fetchall()
    assert not list((trace / "state/runs/2/evidence").iterdir())


def test_header_does_not_invent_cases(trace):
    summary = trace / "summary_report.xml"
    summary.write_text('<testsuites disabled="10" failures="2" unavailable="1"/>')
    report = report_analyze(".")
    assert report["report_header"] == {"disabled": 10, "failures": 2, "unavailable": 1}
    assert report["counts"]["skipped"] == 1 and report_triage(".")["total"] == 3
    summary.write_text("<!DOCTYPE root><root/>")
    assert report_analyze(".")["report_header"] == {}
