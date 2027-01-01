import gzip

import pytest
from debugloop_analysis import issue_analyze, log_extract, report_analyze, report_failed_cases
from debugloop_core.analyzers import analyzers
from defusedxml.common import DTDForbidden


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "reports"
    folder.mkdir()
    monkeypatch.setenv("DEBUGLOOP_DATA_ROOT", str(folder))
    return folder


def test_detail_over_summary(root):
    (root / "summary_report.xml").write_text("<testsuite><testcase result='true'/></testsuite>")
    (root / "result").mkdir()
    (root / "result" / "Module.xml").write_text("""<testsuites xmlns="urn:x">
        <testsuite name="Suite">
          <testcase name="ok" result="true"/>
          <testcase name="broken" result="true"><failure message="timeout"/></testcase>
          <testcase name="failure" result="false" message="assertion"/>
          <testcase name="blocked" status="blocked"/>
          <testcase name="skip" status="ignored" result="false"/>
          <testcase name="unexpected"/>
        </testsuite></testsuites>""")
    report = report_analyze(".")
    assert report["counts"] == {"passed": 1, "blocked": 1, "failed": 2, "skipped": 1, "unknown": 1}
    assert list(report["modules"]) == ["Module"]
    first = report_failed_cases(".", limit=1)
    assert first["has_more"]
    assert first["cases"][0]["reason"] == "timeout"
    assert first["cases"][0]["suite"] == "Suite"
    assert report_failed_cases(".", offset=1)["cases"][0]["name"] == "failure"


def test_invalid_xml_and_symlinks(root):
    with pytest.raises(ValueError):
        report_analyze(".")
    (root / "summary_report.xml").write_text("<!DOCTYPE root><root/>")
    with pytest.raises(DTDForbidden):
        report_analyze(".")
    (root / "result").symlink_to(root.parent)
    with pytest.raises(ValueError):
        report_analyze(".")
    (root / "hilog.log").symlink_to(root.parent)
    with pytest.raises(ValueError):
        log_extract("hilog.log", "test")


def test_log_paging_and_overlap(root):
    with gzip.open(root / "hilog.gz", "wt") as f:
        f.write("line\n" * 96 + "match\n" * 3 + "尾部\n" * 5)
    first = log_extract("hilog.gz", "match", context=3, start_line=95)
    assert [r["line"] for r in first["lines"]] == list(range(95, 103))
    assert first["lines"][-1]["text"] == "尾部"
    (root / "sample.log").write_text("match\n" * 100 + "after\n" * 3)
    first = log_extract("sample.log", "match")
    second = log_extract("sample.log", "match", start_line=first["next_line"])
    assert len(first["lines"]) == 100
    assert [r["line"] for r in second["lines"]] == [101, 102]


def test_issue_does_not_invent_facts():
    assert issue_analyze("no audio", actual="silent")["missing"] == ["expected", "reproduction"]


def test_entrypoint_discovery(monkeypatch):
    class Example:
        name = "example"

        def load(self):
            return self

    monkeypatch.setattr("debugloop_core.analyzers.entry_points", lambda group: [Example()])
    analyzers.cache_clear()
    try:
        assert isinstance(analyzers()["example"], Example)
    finally:
        analyzers.cache_clear()
