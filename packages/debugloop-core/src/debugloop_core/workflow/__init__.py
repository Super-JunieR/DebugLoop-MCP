"""Stage contracts are supplied by installed providers. Stages name the next work due."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import entry_points
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class Artifact(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )
    evidence_ids: list[PositiveInt] = Field(min_length=1)


@dataclass(frozen=True)
class Transition:
    stage: str
    outcome: Literal["passed", "limited", "waiver_ready", "failed"] | None = None
    status: str = "running"


@dataclass(frozen=True)
class Workflow:
    models: dict[str, type[Artifact]]
    examples: dict[str, dict]
    transition: Callable[[str, Artifact, dict, list[int]], Transition]
    rollback: tuple[str, ...]
    actions: dict[str, tuple[str, ...]]

    def guide(self, stage):
        if stage == "done":
            return {"stage": "done", "required": []}
        if stage not in self.models:
            raise ValueError("Unknown stage")
        model = self.models[stage]
        return {
            "stage": stage,
            "instructions": model.__doc__,
            "schema": model.model_json_schema(),
            "example": self.examples[stage],
            "actions": self.actions.get(stage, ()),
        }


@lru_cache
def definitions():
    result = {}
    for entry in entry_points(group="debugloop.workflows"):
        if entry.name in result:
            raise RuntimeError(f"Duplicate workflow: {entry.name}")
        result[entry.name] = entry.load()
    return result


def definition(run):
    name = run["workflow"]
    if name not in definitions():
        raise ValueError(f"Workflow provider not installed: {name}")
    return definitions()[name]
