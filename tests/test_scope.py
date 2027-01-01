import pytest
from debugloop_core import authorization as auth
from debugloop_core import tasks
from debugloop_core.state import database, get_run


def test_selection_and_revocation(report):
    with database(write=True) as db:
        for key in (2, 3):
            tasks.assign(db, get_run(db, 1), key, [key], {key: 1}, "test", False)
        scope = auth.Scope(
            workspace=str(report), actions=["ota_upgrade"], serial="A", product="board"
        )
        auth.grant(db, {2: 2, 3: 2}, "first", scope)
        assert not auth.grants(db, 4)
        assert not auth.check(db, get_run(db, 2), scope)["allowed"]
        db.execute("UPDATE runs SET stage='ota' WHERE id IN (2,3)")
        assert auth.check(db, get_run(db, 2), scope)["allowed"]
        for key in ("workspace", "product", "serial"):
            assert not auth.check(db, get_run(db, 2), scope.model_copy(update={key: "changed"}))[
                "allowed"
            ]
        with pytest.raises(ValueError):
            auth.revoke(db, 1, {2: 3, 3: 1}, "second", "stale")
        assert auth.check(db, get_run(db, 2), scope)["allowed"]
        auth.revoke(db, 1, {2: 3}, "second", "stop")
        assert not auth.check(db, get_run(db, 2), scope)["allowed"]
        assert auth.check(db, get_run(db, 3), scope)["allowed"]


def test_required_scope():
    for action in ("ota_upgrade", "git_push", "mr_create", "shell"):
        with pytest.raises(ValueError):
            auth.Scope(workspace="/src", actions=[action])
