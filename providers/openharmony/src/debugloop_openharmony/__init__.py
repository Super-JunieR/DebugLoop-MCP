"""OpenHarmony xDevice result XML and plain/gzipped hilog."""

import gzip
from collections.abc import Iterator
from pathlib import Path

from debugloop_core.analyzers import TestCase
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException


def classify(case) -> tuple[str, str]:
    status = case.get("status", "").strip().lower()
    result = case.get("result", "").strip().lower()
    reason = case.get("message", "")
    children = {child.tag.rsplit("}", 1)[-1]: child for child in case}
    for tag in ("failure", "error"):
        if tag in children:
            child = children[tag]
            reason = child.get("message") or child.text or reason
            break
    if (
        status == "blocked"
        or result == "blocked"
        or "ShellCommandUnresponsiveException" in reason
        or (status in {"disable", "disabled"} and "mark blocked" in reason.lower())
    ):
        return "blocked", reason
    if "failure" in children or "error" in children or status in {"failed", "fail", "error"}:
        return "failed", reason
    skipped = {"skipped", "disable", "disabled", "skip", "ignored", "notrun"}
    if result in skipped or status in skipped or "skipped" in children:
        return "skipped", reason
    if result in {"true", "pass", "passed", "success", "0"}:
        return "passed", reason
    if result in {"false", "failure", "fail", "failed", "error", "1"}:
        return "failed", reason
    return "unknown", reason


class OpenHarmony:
    formats = ("xdevice XML", "hilog", "hilog.gz")

    def cases(self, directory: Path) -> Iterator[TestCase]:
        if not directory.is_dir():
            raise ValueError("Expected an xDevice report directory")
        result = directory / "result"
        if result.is_symlink():
            raise ValueError("Symlinked result directories are not supported")
        modules = sorted(result.glob("*.xml"))
        for source in modules or [directory / "summary_report.xml"]:
            if not source.is_file() or source.is_symlink():
                raise ValueError("Expected result/*.xml or summary_report.xml inside the report")
            root = ElementTree.parse(source, forbid_dtd=True).getroot()
            module = source.stem if modules else root.get("name", "")
            count = 0
            for suite in root.iter():
                if suite.tag.rsplit("}", 1)[-1] != "testsuite":
                    continue
                for case in suite:
                    if case.tag.rsplit("}", 1)[-1] != "testcase":
                        continue
                    count += 1
                    state, reason = classify(case)
                    yield TestCase(
                        module=suite.get("modulename") or module,
                        suite=case.get("classname") or suite.get("name", ""),
                        name=case.get("name", ""),
                        status=state,
                        reason=reason[:512],
                        source=str(source.relative_to(directory)),
                    )
            if not count or root.get("unavailable", "").strip().lower() in {"true", "1", "yes"}:
                yield TestCase(
                    module=module,
                    suite="",
                    name="",
                    status="unknown",
                    reason=root.get("message") or "Module unavailable or empty",
                    source=str(source.relative_to(directory)),
                )

    def report_header(self, directory: Path) -> dict[str, int]:
        """Keep declared totals separate from enumerable cases, including unavailable modules."""
        path = directory / "summary_report.xml"
        if path.is_symlink() or not path.is_file():
            return {}
        try:
            with path.open("rb") as stream:
                _, root = next(ElementTree.iterparse(stream, events=("start",), forbid_dtd=True))
                return {
                    key: int(value)
                    for key in ("tests", "failures", "errors", "disabled", "ignored", "unavailable")
                    if (value := root.get(key, "")).isdecimal() and len(value) <= 18
                }
        except (OSError, ElementTree.ParseError, DefusedXmlException, StopIteration):
            # A bad optional summary must not suppress valid per-module details.
            return {}

    def log_files(self, directory: Path, module: str) -> Iterator[Path]:
        """Never scan a different module, or follow log directory aliases."""
        if not module or module in (".", "..") or Path(module).name != module:
            return
        base = directory / "log" / module
        if not base.is_dir() or base.resolve() != base:
            return
        for path in sorted(base.rglob("*")):
            if path.is_symlink() or not path.is_file() or path.resolve() != path:
                continue
            if (
                path.name == "module_run.log"
                or path.name.startswith("hilog")
                or path.name.endswith((".log", ".log.gz"))
            ):
                yield path

    def lines(self, path: Path) -> Iterator[str]:
        if not path.is_file() or not (
            path.name.startswith("hilog") or path.name.endswith((".log", ".log.gz"))
        ):
            raise ValueError("Expected a hilog* or *.log file, optionally gzipped")
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8", errors="replace") as stream:
            yield from stream


analyzer = OpenHarmony()
