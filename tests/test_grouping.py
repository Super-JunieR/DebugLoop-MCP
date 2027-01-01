import pytest
from debugloop_core import tasks
from debugloop_core.state import database, get_run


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


def test_assignment(report):
    with database(write=True) as db:
        for owner, items in [(2, range(1, 6)), (3, range(6, 9)), (4, range(9, 13))]:
            tasks.assign(db, get_run(db, 1), owner, list(items), {owner: 1}, "test", False)
        before = get_run(db, 1)
        for expected, move in [({3: 2}, False), ({2: 1, 3: 2}, True)]:
            with pytest.raises(ValueError):
                tasks.assign(db, before, 3, [1], expected, "test", move)
        assert tasks.assigned(db, 2) == [1, 2, 3, 4, 5]
        children = [get_run(db, i) for i in (2, 3, 4)]
        for child, outcome in zip(children, ("passed", "limited", "waiver_ready")):
            child.update(status="completed", outcome=outcome)
        counts = tasks.aggregate(db, before, children)
        assert [counts[k] for k in ("passed", "limited", "waiver_ready", "remaining")] == [
            5,
            3,
            4,
            0,
        ]
        assert before["outcome"] == "limited"
        tasks.assign(db, get_run(db, 1), 3, [1], {2: 2, 3: 2}, "test", True)
        assert tasks.assigned(db, 3) == [1, 6, 7, 8]
        assert (
            db.execute("SELECT count(*) FROM case_assignments WHERE case_id=1").fetchone()[0] == 2
        )
