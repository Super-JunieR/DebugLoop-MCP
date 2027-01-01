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
