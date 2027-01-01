"""Bound non-interactive commands. Never forward command stderr or authentication data."""

import json
import os
import re
import subprocess
from urllib.parse import quote


def execute(program: str, *args: str, timeout: int = 12) -> str:
    try:
        result = subprocess.run(
            [program, *args],
            check=False,
            timeout=timeout,
            text=True,
            errors="replace",
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GLAB_CHECK_UPDATE": "false", "NO_COLOR": "1"},
        )
    except FileNotFoundError:
        raise RuntimeError(f"Install {program} and put it on the server PATH") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{program} timed out after {timeout}s") from None
    if result.returncode:
        raise RuntimeError(
            f"{program} failed (exit {result.returncode}). Check local configuration and access."
        )
    return result.stdout.strip()


def gitlab_host() -> str:
    host = os.getenv("DEBUGLOOP_GITLAB_HOST", "")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]+)?", host):
        raise ValueError("Set DEBUGLOOP_GITLAB_HOST to a trusted glab hostname")
    return host


def gitlab_get(resource: str, project: str = "") -> dict:
    if project:
        parts = project.split("/")
        if any(not re.fullmatch(r"[\w.-]+", p) or p in {".", ".."} for p in parts):
            raise ValueError("Expected a GitLab project ID or namespace/project")
        resource = f"projects/{quote(project, safe='')}/{resource}"
    raw = execute("glab", "api", "--hostname", gitlab_host(), "--method", "GET", resource)
    try:
        data = json.loads(raw)
    except ValueError:
        raise RuntimeError("Invalid GitLab JSON response") from None
    if not isinstance(data, dict) or "id" not in data:
        raise RuntimeError("Unexpected GitLab response")
    return data
