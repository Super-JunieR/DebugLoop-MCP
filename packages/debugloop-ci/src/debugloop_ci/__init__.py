from typing import Annotated

from debugloop_core import Tool, argument, serve
from debugloop_core.commands import gitlab_get


def ci_status(
    project: Annotated[str, argument(min_length=1)],
    pipeline_id: Annotated[int, argument(gt=0)],
    expected_sha: str = "",
) -> dict[str, object]:
    """Read a GitLab pipeline. Optional full source SHA guards against stale builds. Never triggers CI."""
    row = gitlab_get(f"pipelines/{pipeline_id}", project)
    if row.get("id") != pipeline_id or not row.get("status"):
        raise ValueError("Unexpected GitLab pipeline")
    result = {key: row.get(key) for key in ("id", "ref", "sha", "status", "web_url", "updated_at")}
    if expected_sha and expected_sha.lower() != str(row.get("sha") or "").lower():
        result["blocked_reason"] = "stale_source"
    return result


TOOLS = [Tool(ci_status, external=True)]


def main() -> None:
    serve("debugloop-ci", TOOLS)
