from typing import Annotated

from debugloop_core import Tool, argument, serve
from debugloop_core.commands import gitlab_get, gitlab_host


def gitlab_auth_status() -> dict[str, object]:
    """Verify the configured glab session by querying the current user. Never returns credentials."""
    user = gitlab_get("user")
    return {"host": gitlab_host(), "authenticated": True, "username": user["username"]}


def mr_inspect(
    project: Annotated[str, argument(min_length=1)], iid: Annotated[int, argument(gt=0)]
) -> dict[str, object]:
    """Inspect a GitLab MR by namespace/project and IID. Returns branches, SHA and head pipeline."""
    mr = gitlab_get(f"merge_requests/{iid}", project)
    fields = ("iid", "title", "state", "source_branch", "target_branch", "sha", "web_url")
    pipeline = mr.get("head_pipeline") or {}
    return {
        **{key: mr.get(key) for key in fields},
        "pipeline_id": pipeline.get("id"),
        "pipeline_status": pipeline.get("status"),
    }


TOOLS = [Tool(gitlab_auth_status, external=True), Tool(mr_inspect, external=True)]


def main() -> None:
    serve("debugloop-gitlab", TOOLS)
