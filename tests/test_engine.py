import json
import subprocess

import pytest
from debugloop_core import evidence, tasks
from debugloop_core.state import database, get_run
from debugloop_core.workflow import Artifact, Transition, Workflow, definitions, engine
from debugloop_openharmony.workflow import definition as flow


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("DEBUGLOOP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEBUGLOOP_DATA_ROOT", str(tmp_path))
    (tmp_path / "proof.log").write_text("fixture")
    return tmp_path


def record(db, stage, **changes):
    result = evidence.register(db, get_run(db, 1), "client", "trace", "proof.log", "confirmed")
    data = flow.examples[stage] | changes | {"evidence_ids": [result["evidence"]["id"]]}
    return engine.advance(db, result["run"], "client", stage, json.dumps(data), "manual")


def test_local_source_and_rewind(workspace):
    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Example",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            text=True,
            cwd=workspace,
        ).strip()

    git("init", "-q")
    source = workspace / "display.cpp"
    source.write_text("one")
    git("add", "display.cpp")
    git("commit", "-qm", "base")
    sha = git("rev-parse", "HEAD")
    with database(write=True) as db:
        tasks.create(db, "Test", str(workspace), "openharmony", "", "investigation", 0, 0, "test")
        record(db, "report")
        record(db, "triage")
        with pytest.raises(ValueError, match="Stale source SHA"):
            record(db, "fix")
        record(db, "fix", source_sha=sha)
        run = record(db, "smoke", source_sha=sha)
        assert not engine.blockers(db, run)
        source.write_text("two")
        assert "fix: stale_source" in engine.blockers(db, run)
        source.write_text("one")
        git("commit", "--allow-empty", "-qm", "changed HEAD")
        assert "fix: stale_source" in engine.blockers(db, run)
        previous = engine.history(db, 1)["fix"]
        run = engine.backtrack(db, run, "test", "fix", "new build")
        assert list(engine.history(db, 1)) == ["report", "triage"]
        with pytest.raises(ValueError, match="Retired evidence"):
            engine.advance(db, run, "client", "fix", json.dumps(previous), "external")


def test_failure_returns_to_fix(workspace):
    with database(write=True) as db:
        tasks.create(db, "Test", str(workspace), "openharmony", "", "investigation", 0, 0, "test")
        for stage in ("report", "triage", "fix", "smoke", "mr", "ci", "ota"):
            record(db, stage)
        failed = record(db, "regression", result="failed", failed=1)
        assert failed["stage"] == "fix" and failed["outcome"] == "failed"
        assert list(engine.history(db, 1)) == ["report", "triage"]
        assert db.execute("SELECT count(*) FROM stage_records WHERE active=0").fetchone()[0] == 6


def test_custom_provider(workspace, monkeypatch):
    class Extra:
        name = "standalone"

        def load(self):
            return Workflow(
                {"report": Artifact},
                {"report": {"evidence_ids": [1]}},
                lambda *args: Transition("done", "passed", "completed"),
                ("report",),
                {},
            )

    definitions.cache_clear()
    monkeypatch.setattr("debugloop_core.workflow.entry_points", lambda group: [Extra()])
    try:
        with database(write=True) as db:
            tasks.create(
                db, "Test", str(workspace), "other", "standalone", "investigation", 0, 0, "test"
            )
            indexed = evidence.register(db, get_run(db, 1), "test", "log", "proof.log", "confirmed")
            result = engine.advance(
                db, indexed["run"], "test", "report", '{"evidence_ids":[1]}', "external"
            )
            assert result["stage"] == "done"
    finally:
        definitions.cache_clear()
