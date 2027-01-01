"""Read-only report/trace correlation and explicit evidence collection."""

import re
import zlib
from collections import Counter, defaultdict, deque
from contextlib import ExitStack
from typing import Annotated

from debugloop_core import argument, evidence, tasks
from debugloop_core.analyzers import analyzer, data_path
from debugloop_core.state import checked, database, get_run, state_root
from mcp.server.fastmcp import Context


def baseline(report_dir, platform, run_id):
    """Use DB IDs for imported reports. Never map a changed report by position alone."""
    imported = None
    if run_id:
        if report_dir:
            raise ValueError("Choose run_id or report_dir, not both")
        with database() as db:
            run = get_run(db, run_id)
            parent = get_run(db, run["parent_id"] or run_id)
            if not parent["report_dir"]:
                raise ValueError("Import a report first or specify report_dir without a run")
            report_dir = parent["report_dir"]
            platform = parent["platform"]
            imported = db.execute(
                "SELECT * FROM cases WHERE report_id=? ORDER BY id", (parent["id"],)
            ).fetchall()
    if not report_dir:
        raise ValueError("Supply report_dir or an imported run_id")
    root = data_path(report_dir)
    provider = analyzer(platform)
    cases = {}
    names = Counter()
    index = 0
    for case in provider.cases(root):
        names[case.module, case.name] += 1
        if case.status in ("passed", "skipped"):
            continue
        index += 1
        if imported is not None:
            if index > len(imported) or any(
                imported[index - 1][key] != val for key, val in case.model_dump().items()
            ):
                raise ValueError("Report baseline changed. Review and import as a new report.")
            row = imported[index - 1]
            if run_id != parent["id"] and row["owner_id"] != run_id:
                continue
            cases[row["id"]] = case
        else:
            cases[index] = case
    if imported is not None and index != len(imported):
        raise ValueError("Report baseline changed. Review and import as a new report.")
    return root, provider, cases, names


def select(cases, ids):
    if set(ids) - cases.keys():
        raise ValueError("Unknown or unassigned case in this report")
    return {key: cases[key] for key in ids} if ids else cases


def hints(case):
    if case.status == "blocked":
        return "blocked", "核对设备在线记录和前序用例，排查连带阻塞。"
    if case.status == "unknown":
        return "unavailable", "核对模块执行日志和报告完整性，确认用例是否实际执行。"
    for pattern, signal, check in (
        (r"timeout|timed out|超时", "timeout", "对齐超时阈值与回调时间，复查超时前的首个异常。"),
        (
            r"permission denied|not permitted|权限",
            "permission",
            "核对测试包签名、授权及实际调用身份。",
        ),
        (r"assert|expect|actual|断言", "assertion", "对照期望值、实际返回值与对应源码分支。"),
        (r"crash|sigsegv|fatal signal", "crash", "核对进程、崩溃栈和用例时间窗口。"),
    ):
        if re.search(pattern, case.reason, re.IGNORECASE):
            return signal, check
    return "failure", "核对失败断言和用例边界，补充复现步骤与设备状态。"


def scan(provider, path, targets, context):
    """Emit bounded line-numbered windows. An exact name is a lead, not a verdict."""
    pattern = re.compile(
        r"(?<![\w])(?:"
        + "|".join(re.escape(n) for n in sorted(targets, key=len, reverse=True))
        + r")(?![\w])"
    )
    previous = deque(maxlen=context)
    pending = []
    found = {}
    failures = set()
    failure = re.compile(r"fail(?:ed|ure)?\b|assert|expect|actual|timeout|超时|失败", re.IGNORECASE)
    for line_no, text in enumerate(provider.lines(path), 1):
        line = {"line": line_no, "text": text.rstrip()[:512]}
        for window in pending:
            window["lines"].append(line)
        pending = [w for w in pending if w["hit"] + context > line_no]
        if '"itName"' not in text:
            for match in pattern.finditer(text):
                name = match.group()
                if name in failures:
                    continue
                if failure.search(text):
                    failures.add(name)
                elif name in found:
                    continue
                window = {
                    "hit": line_no,
                    "failure_hint": name in failures,
                    "lines": [*previous, line],
                }
                if context:
                    pending.append(window)
                found[name] = window
        previous.append(line)
        if len(failures) == len(targets) and not pending:
            break
    return found


def correlate(root, provider, cases, names, context):
    results = {}
    modules = defaultdict(dict)
    for key, case in cases.items():
        signal, check = hints(case)
        item = {
            "case_id": key,
            **case.model_dump(),
            "signal": signal,
            "next_check": check,
            "root_cause": "unresolved",
            "matches": [],
            "correlation": "not_found",
        }
        results[key] = item
        if not case.name:
            item["correlation"] = "no_case_name"
        elif names[case.module, case.name] != 1:
            item["correlation"] = "ambiguous"
        else:
            modules[case.module][case.name] = key
    warnings = []
    for module, targets in modules.items():
        for path in provider.log_files(root, module):
            active = {name for name, key in targets.items() if len(results[key]["matches"]) < 3}
            if not active:
                break
            relative = str(path.relative_to(root))
            try:
                found = scan(provider, path, active, context)
            except (OSError, EOFError, zlib.error):
                warnings.append(f"Unreadable log: {relative}")
                continue
            for name, window in found.items():
                item = results[targets[name]]
                item["matches"].append({"path": relative, **window})
                item["correlation"] = "name_match"
    for item in results.values():
        item["matches"].sort(key=lambda m: not m["failure_hint"])
    return {"cases": list(results.values()), "warnings": warnings}


def report_triage(
    report_dir: str = "",
    run_id: int = 0,
    platform: str = "openharmony",
    case_ids_json: str = "[]",
    offset: Annotated[int, argument(ge=0)] = 0,
    limit: Annotated[int, argument(ge=1, le=50)] = 10,
    context: Annotated[int, argument(ge=0, le=5)] = 2,
) -> dict[str, object]:
    """Correlate exceptions to module-local logs by exact case name. Use report_dir OR an imported parent/issue run_id. IDs are local to that mode."""
    root, provider, cases, names = baseline(report_dir, platform, run_id)
    if not hasattr(provider, "log_files"):
        raise ValueError("This provider does not support log discovery")
    selected = select(cases, tasks.ids(case_ids_json))
    page = dict(list(selected.items())[offset : offset + limit])
    return {
        **correlate(root, provider, page, names, context),
        "total": len(selected),
        "next_offset": offset + limit if offset + limit < len(selected) else None,
    }


def evidence_collect(
    ctx: Context, run_id: int, revision: int, case_ids_json: str = "[]", snapshot: bool = False
) -> dict[str, object]:
    """Index report and matching log references on a triage issue. No automated root cause or stage changes."""
    root, provider, cases, names = baseline("", "", run_id)
    chosen = select(cases, tasks.ids(case_ids_json))
    if not 1 <= len(chosen) <= 50:
        raise ValueError("Select 1 to 50 assigned cases")
    if not hasattr(provider, "log_files"):
        raise ValueError("This provider does not support log discovery")
    result = correlate(root, provider, chosen, names, 2)
    grouped = defaultdict(set)
    for row in result["cases"]:
        grouped["report", row["source"], 0, 0].add(row["case_id"])
        for match in row["matches"]:
            lines = match["lines"]
            grouped["log", match["path"], lines[0]["line"], lines[-1]["line"]].add(row["case_id"])
    client = ctx.session.client_params.clientInfo.name[:100]
    items = []
    with ExitStack() as cleanup:
        with database(write=True) as db:
            run = checked(db, run_id, revision)
            if not run["parent_id"] or run["stage"] != "triage" or run["status"] == "cancelled":
                raise ValueError("Select an active report child at triage")
            for (kind, path, start, end), ids in grouped.items():
                output = evidence.register(
                    db,
                    run,
                    client,
                    kind,
                    str(root / path),
                    "confirmed",
                    case_ids=sorted(ids),
                    first_line=start,
                    last_line=end,
                    snapshot=snapshot,
                )
                if stored := output["evidence"]["snapshot"]:
                    cleanup.callback((state_root() / stored).unlink, missing_ok=True)
                items.append(output["evidence"])
                run = output["run"]
        cleanup.pop_all()
    return {
        "run": run,
        "evidence": items,
        "warnings": result["warnings"],
        "unmatched": [row["case_id"] for row in result["cases"] if not row["matches"]],
    }
