import pytest
from debugloop_core import tasks
from debugloop_core.state import database


@pytest.fixture
def report(tmp_path, monkeypatch):
    monkeypatch.setenv("DEBUGLOOP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEBUGLOOP_DATA_ROOT", str(tmp_path))
    cases = "".join(
        f'<testcase name="c{i}" result="{v}"/>'
        for i, v in enumerate(["false"] * 10 + ["blocked", "other", "true"])
    )
    (tmp_path / "summary_report.xml").write_text(f'<testsuite name="S">{cases}</testsuite>')
    with database(write=True) as db:

        def create(parent=0, rev=0):
            return tasks.create(
                db,
                "Report",
                str(tmp_path),
                "openharmony",
                "",
                "report" if not parent else "issue",
                parent,
                rev,
                "test",
            )

        parent = create()
        assert tasks.import_report(db, parent, ".", "test")["exceptions"] == 12
        for rev in (2, 3, 4):
            create(1, rev)
    return tmp_path
