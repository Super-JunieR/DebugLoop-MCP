"""Generate review-only OpenHarmony drafts in a private, fresh output directory."""

import json
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from collections import defaultdict
from contextlib import ExitStack
from itertools import islice
from pathlib import Path
from typing import Literal

from debugloop_core import evidence, tasks
from debugloop_core.analyzers import data_path
from debugloop_core.state import checked, database
from debugloop_core.workflow.engine import blockers, history
from mcp.server.fastmcp import Context
from pydantic import BaseModel, ConfigDict, PositiveInt, TypeAdapter

from .triage import baseline, correlate, select


class Metadata(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )
    category: Literal["ACTS", "HATS", "DCTS"] = "ACTS"
    device: str = ""
    version: str = ""
    environment: str = ""
    report: str = ""


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    path: str
    line: PositiveInt


def clean(text):
    """Remove obvious identifiers before rendering any text or image. Still needs manual review."""
    text = re.sub(r"[\x00-\x1f]+", " ", text)
    text = re.sub(
        r"(?i)(authorization|password|token|secret|api_key|serial|\bsn)\s*[:=]\s*.*",
        r"\1=[redacted]",
        text,
    )
    text = re.sub(
        r"(?i)(https?://\S+|(?:glpat-|github_pat_|ghp_)\S+|(?:/home/|/mnt/|[A-Z]:[\\/])\S+|\b[\da-f]{20,}\b|\b(?:\d{1,3}\.){3}\d{1,3}\b)",
        "[redacted]",
        text,
    )
    return text.strip()


def identifier(value):
    if (
        not re.fullmatch(r"[\w][\w.-]{0,119}", value)
        or ".." in value
        or value.endswith(".")
        or clean(value) != value
    ):
        raise ValueError("Every case requires a safe module, suite and case name")
    return value


def extract_source(ref):
    path = evidence.local(ref.path)
    if path.suffix.lower() not in {
        ".h",
        ".hpp",
        ".c",
        ".cc",
        ".cpp",
        ".ets",
        ".js",
        ".ts",
        ".java",
        ".kt",
        ".py",
        ".rs",
    }:
        raise ValueError("Expected a source file in the data directory")
    start = max(1, ref.line - 4)
    with path.open(encoding="utf-8", errors="replace") as stream:
        lines = [
            (no, clean(text[:512]))
            for no, text in enumerate(islice(stream, start - 1, ref.line + 4), start)
        ]
    if not any(no == ref.line for no, _ in lines):
        raise ValueError("Source line outside file")
    return clean(path.name), ref.line, lines


def prepare_suite(folder, items, meta, cause, reason, sources, missing):
    from .document import render_block

    suite = items[0]["suite"]
    module = items[0]["module"]
    report = f"evidence/{suite}-report.txt"
    excerpts = []
    attachments = [report]
    for row in items:
        key = row["case_id"]
        row["reason"] = clean(row["reason"])
        row["excerpt"] = f"{module}#{suite}#{row['name']} · {row['status']} · {row['reason']}"
        row["refs"] = [report]
        row["shots"] = {}
        excerpts.append(row["excerpt"])
        windows = {}
        if row["matches"]:
            match = row["matches"][0]
            windows["log"] = (
                clean(Path(match["path"]).name),
                match["hit"],
                [(l["line"], clean(l["text"])) for l in match["lines"]],
            )
        if str(key) in sources:
            windows["code"] = extract_source(sources[str(key)])
        for kind in ("log", "code"):
            if kind not in windows:
                missing.append(f"case {key}: {kind}")
                continue
            source, line, lines = windows[kind]
            title = f"{source}:{line}"
            shot = f"screenshots/{module}-{suite}-{key}-{kind}.png"
            render_block(lines, title, folder / shot, line)
            row["shots"][kind] = shot
            row["refs"].append(title)
            excerpts.append(title + "\n" + "\n".join(f"{i} {t}" for i, t in lines))
            attachments.append(shot)
    (folder / report).write_text("\n".join(excerpts) + "\n", encoding="utf-8")
    cases = [i["name"] for i in items]
    case_text = "\n".join(f"- {module}#{suite}#{name}" for name in cases)
    body = f"""1. 失败用例
设备代号  {meta.device or "待补充"}
测试报告  {meta.report or "待补充"}
- {report}
{case_text}

2. 失败原因
{cause}

3. 申请豁免理由
{reason}
"""
    txt = f"{suite}.txt"
    (folder / txt).write_text(body, encoding="utf-8")
    return {
        "moduleName": module,
        "testsuite": suite,
        "testCategory": meta.category,
        "testcases": cases,
        "caseCount": len(cases),
        "waiverReason": reason,
        "attachmentTxt": f"{module}/{txt}",
        "attachmentPath": f"{module}/{suite}-豁免材料.zip",
        "caseIds": [i["case_id"] for i in items],
        "members": [txt, f"{module}-豁免说明.docx", *attachments],
    }


def build(output, items, meta, cause, reason, sources):
    from .document import build_doc

    root = output / "exemption" / meta.category.capitalize()
    missing = [key for key, val in meta.model_dump().items() if not val]
    records = []
    groups = defaultdict(lambda: defaultdict(list))
    seen = set()
    for row in items:
        key = tuple(identifier(row[k]) for k in ("module", "suite", "name"))
        if key in seen:
            raise ValueError("Duplicate case identity. Review repeated runs separately")
        seen.add(key)
        groups[key[0]][key[1]].append(row)
    for module, suites in groups.items():
        folder = root / module
        (folder / "evidence").mkdir(parents=True)
        batch = [
            prepare_suite(folder, rows, meta, cause, reason, sources, missing)
            for rows in suites.values()
        ]
        build_doc(folder, module, suites, meta, cause, reason)
        for record in batch:
            with zipfile.ZipFile(
                root / record["attachmentPath"], "x", zipfile.ZIP_DEFLATED
            ) as archive:
                for member in record["members"]:
                    archive.write(folder / member, member)
        records.extend(batch)
    (root / "records.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest = {
        "category": meta.category,
        "missing": missing,
        "files": {
            str(path.relative_to(output)): evidence.digest(path)
            for path in root.rglob("*")
            if path.is_file()
        },
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return root, records, missing


def verify(output):
    files = {}
    for path in output.rglob("*"):
        if path.is_symlink():
            raise ValueError("Symlinks not permitted inside a draft")
        if path.is_file() and path != output / "manifest.json":
            files[str(path.relative_to(output))] = evidence.digest(path)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    missing = TypeAdapter(list[str]).validate_python(manifest["missing"], strict=True)
    if manifest["files"] != files:
        raise ValueError("Changed, missing or extra files in draft")
    category = Metadata(category=manifest["category"]).category
    root = output / "exemption" / category.capitalize()
    records = json.loads((root / "records.json").read_text(encoding="utf-8"))
    if not isinstance(records, list) or not records:
        raise ValueError("Missing draft records")
    seen = set()
    seen_ids = set()
    expected_files = {root / "records.json"}
    gaps = {m for m in missing if m not in {"device", "version", "environment", "report"}}
    for r in records:
        module, suite = identifier(r["moduleName"]), identifier(r["testsuite"])
        if (module, suite) in seen or r["testCategory"] != category:
            raise ValueError("Duplicate suite or incorrect category")
        seen.add((module, suite))
        folder = root / module
        txt = f"{suite}.txt"
        archive = f"{suite}-豁免材料.zip"
        if r["attachmentTxt"] != f"{module}/{txt}" or r["attachmentPath"] != f"{module}/{archive}":
            raise ValueError("Attachment mismatch")
        body = (folder / txt).read_text(encoding="utf-8")
        parts = re.split(r"(?m)^([123]\. (?:失败用例|失败原因|申请豁免理由))$", body)
        if parts[1::2] != ["1. 失败用例", "2. 失败原因", "3. 申请豁免理由"] or not all(
            p.strip() for p in parts[2::2]
        ):
            raise ValueError("Invalid three-section draft")
        cases = [
            identifier(name)
            for name in TypeAdapter(list[str]).validate_python(r["testcases"], strict=True)
        ]
        ids = TypeAdapter(list[PositiveInt]).validate_python(r["caseIds"], strict=True)
        if (
            not cases
            or len(ids) != len(cases)
            or len(set(ids)) != len(ids)
            or seen_ids.intersection(ids)
            or type(r["caseCount"]) is not int
            or len(r["waiverReason"]) > 5000
            or len(set(cases)) != len(cases)
            or len(cases) != r["caseCount"]
            or parts[-1].strip() != r["waiverReason"]
        ):
            raise ValueError("Case or waiver reason mismatch")
        if [l for l in parts[2].splitlines() if l.startswith("- ") and "#" in l] != [
            f"- {module}#{suite}#{n}" for n in cases
        ]:
            raise ValueError("Case list mismatch")
        report = f"evidence/{suite}-report.txt"
        if f"- {report}" not in parts[2].splitlines():
            raise ValueError("Missing evidence reference")
        expected = {txt, f"{module}-豁免说明.docx", report}
        seen_ids.update(ids)
        for key in ids:
            for kind in ("log", "code"):
                gap = f"case {key}: {kind}"
                if gap in gaps:
                    gaps.remove(gap)
                else:
                    expected.add(f"screenshots/{module}-{suite}-{key}-{kind}.png")
        expected_files.add(folder / archive)
        expected_files.update(folder / name for name in expected)
        with zipfile.ZipFile(folder / archive) as bundle:
            if sorted(bundle.namelist()) != sorted(expected) or sorted(r["members"]) != sorted(
                expected
            ):
                raise ValueError("Invalid attachment contents")
            for member in expected:
                source = folder / member
                info = bundle.getinfo(member)
                if (
                    stat.S_ISLNK(info.external_attr >> 16)
                    or info.file_size != source.stat().st_size
                ):
                    raise ValueError("Invalid ZIP member")
                with bundle.open(info) as packed, source.open("rb") as original:
                    for chunk in iter(lambda: original.read(65536), b""):
                        if packed.read(len(chunk)) != chunk:
                            raise ValueError("Archive differs from local draft")
    if gaps or {output / file for file in files} != expected_files:
        raise ValueError("Draft files or missing items do not match records")
    return {
        "valid": True,
        "suites": len(records),
        "cases": sum(r["caseCount"] for r in records),
        "missing": missing,
        "complete": not missing,
    }


def waiver_validate(draft_dir: str) -> dict[str, object]:
    """Check a local DebugLoop draft against its manifest, records and ZIPs. Never extracts or submits."""
    path = data_path(draft_dir)
    if path.parent != data_path(".") / "debugloop-drafts":
        raise ValueError("Select a generated draft directory")
    try:
        return verify(path)
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
        RuntimeError,
    ) as exc:
        return {"valid": False, "error": str(exc)}


def check_issue(db, run_id, revision):
    run = checked(db, run_id, revision)
    if (
        not run["parent_id"]
        or run["stage"] != "waiver"
        or run["workflow"] != "openharmony"
        or blockers(db, run)
    ):
        raise ValueError(
            "Select an active OpenHarmony report issue at waiver with current evidence"
        )
    if history(db, run_id).get("triage", {}).get("classification") != "test":
        raise ValueError("Only test-side issues can prepare a waiver")
    return run


def waiver_prepare(
    ctx: Context,
    cause: str,
    justification: str,
    report_dir: str = "",
    case_ids_json: str = "[]",
    run_id: int = 0,
    revision: int = 0,
    metadata_json: str = "{}",
    source_refs_json: str = "{}",
) -> dict[str, object]:
    """Prepare local test-side drafts only. Use a waiver issue + revision or report_dir + explicit case IDs. Metadata: category/device/version/report/environment. Map case IDs to {path,line} for source excerpts."""
    cause, reason = clean(cause), clean(justification)
    if not cause or not reason or len(reason) > 5000:
        raise ValueError("Provide a cause and a 1–5000 character justification")
    if run_id:
        with database() as db:
            check_issue(db, run_id, revision)
    elif not tasks.ids(case_ids_json):
        raise ValueError("Explicitly select test-side case IDs from report_triage")
    root, provider, cases, names = baseline(report_dir, "openharmony", run_id)
    selected = select(cases, tasks.ids(case_ids_json))
    if not 1 <= len(selected) <= 50 or (run_id and len(selected) != len(cases)):
        raise ValueError("Select 1–50 cases. A workflow draft must cover the entire issue.")
    meta = Metadata.model_validate_json(metadata_json)
    meta = Metadata(**{field: clean(val) for field, val in meta.model_dump().items()})
    sources = TypeAdapter(dict[str, Source]).validate_json(source_refs_json)
    if set(sources) - {str(k) for k in selected}:
        raise ValueError("Unknown case ID for source excerpt")
    result = correlate(root, provider, selected, names, 2)
    output_root = data_path(".") / "debugloop-drafts"
    if output_root.is_symlink():
        raise ValueError("Unsafe output directory")
    output_root.mkdir(mode=0o700, exist_ok=True)
    with ExitStack() as cleanup, tempfile.TemporaryDirectory(dir=output_root) as tmp:
        output = Path(tmp)
        category, records, missing = build(output, result["cases"], meta, cause, reason, sources)
        validation = verify(output)
        final = output.with_name("draft-" + output.name)
        root_relative = category.relative_to(output)
        output.rename(final)
        cleanup.callback(shutil.rmtree, final)
        base = final / root_relative
        response = {
            "draft_dir": str(final),
            "records": str(base / "records.json"),
            "validation": validation,
            "warnings": result["warnings"],
            "review_required": True,
            "submitted": False,
            "attachments": [str(base / r["attachmentPath"]) for r in records],
        }
        if run_id:
            with database(write=True) as db:
                run = check_issue(db, run_id, revision)
                if missing:
                    cleanup.pop_all()
                    return response
                ids = []
                for r, path in zip(records, response["attachments"]):
                    registered = evidence.register(
                        db,
                        run,
                        ctx.session.client_params.clientInfo.name[:100],
                        "waiver",
                        path,
                        "confirmed",
                        case_ids=r["caseIds"],
                    )
                    run = registered["run"]
                    ids.append(registered["evidence"]["id"])
                response.update(
                    run=run,
                    waiver_payload={
                        "case_ids": sorted(selected),
                        "cases": [f"{c.module}#{c.suite}#{c.name}" for c in selected.values()],
                        "cause": cause,
                        "justification": reason,
                        "materials": response["attachments"],
                        "evidence_ids": ids,
                    },
                )
        cleanup.pop_all()
    return response
