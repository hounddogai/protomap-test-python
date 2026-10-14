"""Capped mapping checkpoints: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class CappedMappingCheckpointStatus(StrEnum):
    """Where a capped mapping checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedMappingCheckpoint:
    """One capped mapping checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    category: str
    null_ratio: float
    status: CappedMappingCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMappingCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedMappingCheckpointStatus) -> bool:
        match self.status:
            case CappedMappingCheckpointStatus.IDLE:
                match next_:
                    case CappedMappingCheckpointStatus.READY | CappedMappingCheckpointStatus.DRAINING:
                        return True
                return False
            case CappedMappingCheckpointStatus.WARMING:
                return next_ == CappedMappingCheckpointStatus.DRAINING
            case CappedMappingCheckpointStatus.READY:
                return next_ == CappedMappingCheckpointStatus.DRAINING or next_ == CappedMappingCheckpointStatus.STOPPED
            case CappedMappingCheckpointStatus.DRAINING:
                return next_ == CappedMappingCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: CappedMappingCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped mapping checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped mapping checkpoint'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight + self.null_ratio, 2)

    def copy(self) -> CappedMappingCheckpoint:
        return CappedMappingCheckpoint(
            code=self.code,
            title=self.title,
            weight=self.weight,
            category=self.category,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_mapping_checkpoint(code: str, title: str) -> CappedMappingCheckpoint:
    """Starts a capped mapping checkpoint in status idle."""
    return CappedMappingCheckpoint(
        code=code,
        title=title,
        weight=0.0,
        category="",
        null_ratio=0.0,
        status=CappedMappingCheckpointStatus.IDLE,
    )


class CappedMappingCheckpointRule(Protocol):
    """A rule a capped mapping checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CappedMappingCheckpoint) -> list[str]: ...


@dataclass
class CappedMappingCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedMappingCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class CappedMappingCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CappedMappingCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMappingCheckpointRequiredTitleRule:
    message: str

    def check(self, item: CappedMappingCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingCheckpointRequiredCodeRule:
    message: str

    def check(self, item: CappedMappingCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingCheckpointWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedMappingCheckpoint) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedMappingCheckpointValidator:
    """Runs every rule of a capped mapping checkpoint."""

    rules: list[CappedMappingCheckpointRule]

    def validate(self, item: CappedMappingCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMappingCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMappingCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_mapping_checkpoint_validator() -> CappedMappingCheckpointValidator:
    return CappedMappingCheckpointValidator(
        rules=[CappedMappingCheckpointAllowedCodeRule(allowed=[]), CappedMappingCheckpointCodeLengthRule(max_length=255), CappedMappingCheckpointRequiredTitleRule(message="capped mapping checkpoint needs an entry"), CappedMappingCheckpointRequiredCodeRule(message="capped mapping checkpoint needs this field"), CappedMappingCheckpointWeightRangeRule(min=1.1, max=3042.7)],
    )


class CappedMappingCheckpointStep(Protocol):
    """One step of the capped mapping checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMappingCheckpoint, value: float) -> float: ...


@dataclass
class CapCappedMappingCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMappingCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedMappingCheckpointNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: CappedMappingCheckpoint, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumCappedMappingCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedMappingCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedMappingCheckpointEngine:
    """Runs the capped mapping checkpoint steps in order and keeps a trace of each."""

    steps: list[CappedMappingCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedMappingCheckpoint) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedMappingCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_mapping_checkpoint_engine() -> CappedMappingCheckpointEngine:
    return CappedMappingCheckpointEngine(
        steps=[CapCappedMappingCheckpointAdjuster(cap=13067.0), CappedMappingCheckpointNullRatioOffsetAdjuster(weight=0.11), MinimumCappedMappingCheckpointAdjuster(minimum=7.8)],
        trace=[],
        floor=1.6,
        ceiling=32150.3,
    )


def capped_mapping_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_capped_mapping_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_mapping_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54405.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54405.0:
            break
        spent += amount
        accepted += 1
    return accepted
