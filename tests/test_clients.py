import json
from types import SimpleNamespace

import pytest
from debugloop_ci import ci_status
from debugloop_core import commands
from debugloop_device import device_inspect, device_list
from debugloop_gitlab import gitlab_auth_status, mr_inspect


def test_gitlab_fixed_get_routes(monkeypatch):
    calls = []

    def fake(args, **kw):
        calls.append(args)
        assert args[:6] == ["glab", "api", "--hostname", "git.example.org", "--method", "GET"]
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "id": 4,
                    "username": "tester",
                    "token": "private",
                    "status": "success",
                    "sha": "abc",
                    "head_pipeline": {"id": 4},
                }
            ),
        )

    monkeypatch.setattr(commands.subprocess, "run", fake)
    monkeypatch.setenv("DEBUGLOOP_GITLAB_HOST", "git.example.org")
    assert gitlab_auth_status() == {
        "host": "git.example.org",
        "username": "tester",
        "authenticated": True,
    }
    assert mr_inspect("group/repo", 2)["pipeline_id"] == 4
    assert calls[-1][-1] == "projects/group%2Frepo/merge_requests/2"
    assert ci_status("group/repo", 4, "def")["blocked_reason"] == "stale_source"
    assert calls[-1][-1] == "projects/group%2Frepo/pipelines/4"
    with pytest.raises(ValueError):
        mr_inspect("../user", 2)
    monkeypatch.delenv("DEBUGLOOP_GITLAB_HOST")
    with pytest.raises(ValueError):
        gitlab_auth_status()
    assert len(calls) == 3


def test_no_credential_output(monkeypatch):
    monkeypatch.setenv("DEBUGLOOP_GITLAB_HOST", "git.example.org")
    monkeypatch.setattr(
        commands.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stderr="secret", stdout="secret"),
    )
    with pytest.raises(RuntimeError) as error:
        gitlab_auth_status()
    assert "secret" not in str(error.value)


def test_only_selected_device(monkeypatch):
    calls = []

    def fake(args, **kw):
        calls.append(args)
        if args[1] == "list":
            return SimpleNamespace(returncode=0, stdout="A\nB\n")
        assert args[:6] == ["hdc", "-t", "B", "shell", "param", "get"]
        return SimpleNamespace(returncode=0, stdout="value")

    monkeypatch.setattr(commands.subprocess, "run", fake)
    assert device_list()["targets"] == ["A", "B"]
    with pytest.raises(ValueError):
        device_inspect("C")
    assert len(calls) == 2
    assert device_inspect("B")["version"] == "value"
    assert len(calls) == 6
