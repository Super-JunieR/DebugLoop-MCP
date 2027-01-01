"""Provider contracts are shared by the aggregate and standalone analysis servers."""

import os
from collections.abc import Iterator
from functools import lru_cache
from importlib.metadata import entry_points
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel


class TestCase(BaseModel):
    module: str
    suite: str
    name: str
    status: Literal["passed", "failed", "blocked", "skipped", "unknown"]
    reason: str
    source: str


class Analyzer(Protocol):
    formats: tuple[str, ...]

    def cases(self, directory: Path) -> Iterator[TestCase]: ...
    def lines(self, path: Path) -> Iterator[str]: ...


@lru_cache
def analyzers() -> dict[str, Analyzer]:
    result = {}
    for entry in entry_points(group="debugloop.analyzers"):
        if entry.name in result:
            raise RuntimeError(f"Duplicate analyzer: {entry.name}")
        result[entry.name] = entry.load()
    return result


def analyzer(name: str) -> Analyzer:
    if name not in analyzers():
        raise ValueError("Unsupported analyzer. See analysis_capabilities.")
    return analyzers()[name]


def data_path(path: str) -> Path:
    root = Path(os.getenv("DEBUGLOOP_DATA_ROOT") or Path.cwd()).expanduser().resolve(strict=True)
    candidate = (root / path).resolve(strict=True)
    if not candidate.is_relative_to(root):
        raise ValueError("Path outside DEBUGLOOP_DATA_ROOT")
    return candidate
