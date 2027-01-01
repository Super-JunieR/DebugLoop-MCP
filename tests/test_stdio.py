"""Launch the installed entry points with actual MCP clients, no model or network needed."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation


@asynccontextmanager
async def connect(service, root, name="test"):
    command = Path(sys.executable).parent / f"debugloop-{service}"
    params = StdioServerParameters(
        command=str(command),
        env={"DEBUGLOOP_STATE_DIR": str(root / "state"), "DEBUGLOOP_DATA_ROOT": str(root)},
    )
    async with (
        stdio_client(params) as streams,
        ClientSession(*streams, client_info=Implementation(name=name, version="1")) as client,
    ):
        await client.initialize()
        yield client


async def call(client, tool, **args):
    response = await client.call_tool(tool, args)
    assert not response.isError, response.content
    assert response.structuredContent == json.loads(response.content[0].text)
    return response.structuredContent


def test_all_entrypoints(tmp_path):
    async def inventory(service):
        async with connect(service, tmp_path) as client:
            tools = (await client.list_tools()).tools
            assert tools
            for tool in tools:
                assert tool.description
                # Keep the DSH JSON Schema subset accepted by the client bridge.
                for spec in tool.inputSchema["properties"].values():
                    assert set(spec) <= {"type", "title", "description", "default", "enum"}
            return {tool.name for tool in tools}

    async def check():
        names = set()
        for service in ("workflow", "analysis", "gitlab", "ci", "device"):
            standalone = await inventory(service)
            assert not names.intersection(standalone)
            names.update(standalone)
        assert names == await inventory("mcp")
        assert len(names) == 32
        assert {"report_triage", "evidence_collect", "waiver_prepare", "waiver_validate"} <= names
        assert {"workflow_resume", "log_extract", "mr_inspect", "ci_status", "device_list"} <= names
        assert not (tmp_path / "state").exists()

    asyncio.run(check())


def test_handoff_and_concurrent_writes(tmp_path):
    async def check():
        async with connect("workflow", tmp_path, "first") as first:
            run = await call(first, "workflow_create", title="Example", workspace=str(tmp_path))
            assert run["created_by"] == "first"
            await call(first, "workflow_create", title="Independent", workspace=str(tmp_path))
            args = {
                "run_id": run["id"],
                "revision": 1,
                "level": "confirmed",
                "summary": "Failure found",
            }
            missing = await first.call_tool("workflow_note", args)
            assert missing.isError and "evidence" in missing.content[0].text
            invalid = await first.call_tool("workflow_list", {"limit": 101})
            assert invalid.isError
            async with connect("mcp", tmp_path, "second") as second:
                args["evidence"] = "result/Example.xml"
                writes = await asyncio.gather(
                    first.call_tool("workflow_note", args), second.call_tool("workflow_note", args)
                )
                assert sum(w.isError for w in writes) == 1
                assert "Stale revision" in next(w.content[0].text for w in writes if w.isError)
                latest = await call(second, "workflow_resume", run_id=run["id"])
                assert latest["run"]["revision"] == 2
                await call(
                    second,
                    "workflow_note",
                    run_id=run["id"],
                    revision=2,
                    level="unresolved",
                    summary="Why?",
                    next_action="Inspect logs",
                )
        async with connect("workflow", tmp_path) as restarted:
            restored = await call(restarted, "workflow_resume", run_id=run["id"])
            assert restored["run"]["revision"] == 3
            assert restored["notes"][-1]["client"] == "second"
            assert (await call(restarted, "workflow_resume", run_id=2))["notes"] == []

    asyncio.run(check())


def test_analysis_tool_roundtrip(tmp_path):
    (tmp_path / "summary_report.xml").write_text(
        '<testsuite modulename="M"><testcase name="C" result="false"/></testsuite>'
    )

    async def check():
        async with connect("mcp", tmp_path) as client:
            assert "openharmony" in (await call(client, "analysis_capabilities"))["providers"]
            summary = await call(client, "report_analyze", report_dir=".")
            assert summary["counts"] == {"failed": 1}
            cases = await call(client, "report_failed_cases", report_dir=".")
            assert cases["cases"][0]["module"] == "M"
            denied = await client.call_tool("report_analyze", {"report_dir": ".."})
            assert denied.isError

    asyncio.run(check())
