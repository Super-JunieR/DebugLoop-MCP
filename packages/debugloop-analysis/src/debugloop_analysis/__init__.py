import re
from collections import Counter, deque
from typing import Annotated

from debugloop_core import Tool, argument, serve
from debugloop_core.analyzers import analyzer, analyzers, data_path

from .triage import evidence_collect, report_triage
from .waiver import waiver_prepare, waiver_validate


def analysis_capabilities() -> dict[str, object]:
    """List locally installed report and log analyzers."""
    return {"providers": {key: list(plugin.formats) for key, plugin in analyzers().items()}}


def issue_analyze(
    description: str, expected: str = "", actual: str = "", reproduction: str = ""
) -> dict[str, object]:
    """Structure an issue and identify missing reproduction details. Root cause remains unresolved."""
    if not description.strip():
        raise ValueError("Describe the issue")
    details = {"expected": expected, "actual": actual, "reproduction": reproduction}
    return {
        "description": description,
        **details,
        "missing": [k for k, v in details.items() if not v.strip()],
        "root_cause": "unresolved",
    }


def report_analyze(report_dir: str, platform: str = "openharmony") -> dict[str, object]:
    """Count enumerated outcomes by module. Compare with separate report_header totals when available."""
    totals = Counter()
    modules = {}
    provider = analyzer(platform)
    directory = data_path(report_dir)
    for case in provider.cases(directory):
        totals[case.status] += 1
        modules.setdefault(case.module, Counter())[case.status] += 1
    return {
        "counts": dict(totals),
        "report_header": provider.report_header(directory)
        if hasattr(provider, "report_header")
        else {},
        "modules": {name: dict(counts) for name, counts in modules.items()},
    }


def report_failed_cases(
    report_dir: str,
    platform: str = "openharmony",
    offset: Annotated[int, argument(ge=0)] = 0,
    limit: Annotated[int, argument(ge=1, le=100)] = 20,
) -> dict[str, object]:
    """Page through failed, blocked or unknown cases with evidence paths, class names and reasons."""
    cases = []
    for case in analyzer(platform).cases(data_path(report_dir)):
        if case.status in ("passed", "skipped"):
            continue
        if offset:
            offset -= 1
            continue
        if len(cases) == limit:
            return {"cases": cases, "has_more": True}
        cases.append(case.model_dump())
    return {"cases": cases, "has_more": False}


def log_extract(
    path: str,
    keyword: Annotated[str, argument(min_length=1)],
    platform: str = "openharmony",
    context: Annotated[int, argument(ge=0, le=10)] = 2,
    start_line: Annotated[int, argument(ge=1)] = 1,
    start_time: str = "",
    end_time: str = "",
) -> dict[str, object]:
    """Find literal text in a log. Optionally bound hits by HH:MM:SS (inclusive, wraps midnight); context can extend past the bounds."""
    clock = re.compile(r"(?<!\d)(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?!\d)")
    if (start_time or end_time) and not (clock.fullmatch(start_time) and clock.fullmatch(end_time)):
        raise ValueError("Pass both times as HH:MM:SS")

    def matches(text):
        if keyword not in text:
            return False
        if not start_time:
            return True
        match = clock.search(text)
        if not match:
            return False
        value = match.group()
        if start_time > end_time:
            return value >= start_time or value <= end_time
        return start_time <= value <= end_time

    provider = analyzer(platform)
    lines = []
    previous = deque(maxlen=context)
    through = 0
    for number, text in enumerate(provider.lines(data_path(path)), 1):
        if number < start_line:
            # A page break can cut through the trailing context of a hit.
            if number >= start_line - context and matches(text):
                through = number + context
            continue
        item = {"line": number, "text": text.rstrip()[:512]}
        if matches(text):
            lines.extend(previous)
            previous.clear()
            through = number + context
        if number <= through:
            lines.append(item)
        else:
            previous.append(item)
        if len(lines) >= 100:
            return {"lines": lines[:100], "next_line": lines[99]["line"] + 1}
    return {"lines": lines, "next_line": None}


TOOLS = [
    Tool(fn)
    for fn in (
        analysis_capabilities,
        issue_analyze,
        report_analyze,
        report_failed_cases,
        log_extract,
        report_triage,
    )
]
TOOLS.append(Tool(evidence_collect, writes=True))
TOOLS.extend([Tool(waiver_prepare, writes=True), Tool(waiver_validate)])


def main() -> None:
    serve("debugloop-analysis", TOOLS)
