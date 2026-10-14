"""Fallback notebook adjustments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackNotebookAdjustmentStatus(StrEnum):
    """Where a fallback notebook adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackNotebookAdjustment:
    """A fallback notebook adjustment as the notebook team keeps it."""

    code: str
    name: str
    score: float
    segment: str
    quantity: int
    accuracy: float
    summary: str
    status: FallbackNotebookAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackNotebookAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackNotebookAdjustmentStatus) -> bool:
        match self.status:
            case FallbackNotebookAdjustmentStatus.CREATED:
                return next_ == FallbackNotebookAdjustmentStatus.VALIDATED or next_ == FallbackNotebookAdjustmentStatus.RETIRED
            case FallbackNotebookAdjustmentStatus.VALIDATED:
                return next_ == FallbackNotebookAdjustmentStatus.PUBLISHED
            case FallbackNotebookAdjustmentStatus.PUBLISHED:
                return next_ == FallbackNotebookAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: FallbackNotebookAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback notebook adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback notebook adjustment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy - self.score, 2)

    def copy(self) -> FallbackNotebookAdjustment:
        return FallbackNotebookAdjustment(
            code=self.code,
            name=self.name,
            score=self.score,
            segment=self.segment,
            quantity=self.quantity,
            accuracy=self.accuracy,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_notebook_adjustment(code: str, name: str) -> FallbackNotebookAdjustment:
    """Starts a fallback notebook adjustment in status created."""
    return FallbackNotebookAdjustment(
        code=code,
        name=name,
        score=0.0,
        segment="",
        quantity=0,
        accuracy=0.0,
        summary="",
        status=FallbackNotebookAdjustmentStatus.CREATED,
    )


class FallbackNotebookAdjustmentRule(Protocol):
    """A rule a fallback notebook adjustment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackNotebookAdjustment) -> list[str]: ...


@dataclass
class FallbackNotebookAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: FallbackNotebookAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackNotebookAdjustmentRequiredSummaryRule:
    message: str

    def check(self, item: FallbackNotebookAdjustment) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackNotebookAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: FallbackNotebookAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackNotebookAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: FallbackNotebookAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class FallbackNotebookAdjustmentSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackNotebookAdjustment) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackNotebookAdjustmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackNotebookAdjustment) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackNotebookAdjustmentValidator:
    """Runs every rule of a fallback notebook adjustment."""

    rules: list[FallbackNotebookAdjustmentRule]

    def validate(self, item: FallbackNotebookAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackNotebookAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackNotebookAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_notebook_adjustment_validator() -> FallbackNotebookAdjustmentValidator:
    return FallbackNotebookAdjustmentValidator(
        rules=[FallbackNotebookAdjustmentCodeLengthRule(max_length=3600), FallbackNotebookAdjustmentRequiredSummaryRule(message="fallback notebook adjustment needs a value"), FallbackNotebookAdjustmentRequiredCodeRule(message="fallback notebook adjustment needs an entry"), FallbackNotebookAdjustmentAllowedNameRule(allowed=["adaptive", "primary", "default"]), FallbackNotebookAdjustmentSegmentLengthRule(max_length=16), FallbackNotebookAdjustmentQuantityRangeRule(min=80, max=1000)],
    )


class FallbackNotebookAdjustmentModifier(Protocol):
    """One step of the fallback notebook adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float: ...


@dataclass
class CapFallbackNotebookAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackNotebookAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackNotebookAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackNotebookAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackNotebookAdjustmentAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingFallbackNotebookAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackNotebookAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackNotebookAdjustmentEngine:
    """Runs the fallback notebook adjustment steps in order and keeps a trace of each."""

    steps: list[FallbackNotebookAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackNotebookAdjustment) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackNotebookAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_notebook_adjustment_engine(flags: Registry) -> FallbackNotebookAdjustmentEngine:
    return FallbackNotebookAdjustmentEngine(
        steps=[CapFallbackNotebookAdjustmentAdjuster(cap=33494.0), PercentFallbackNotebookAdjustmentAdjuster(percent=6.6), FlaggedFallbackNotebookAdjustmentAdjuster(flags=flags, flag="fallback-notebook-adjustment-weighted", percent=-6.6), TieredFallbackNotebookAdjustmentAdjuster(bounds=[630.0, 1685.0, 6037.0, 6868.0], rates=[1.12, 1.01, 0.93, 0.95]), FallbackNotebookAdjustmentAccuracyOffsetAdjuster(weight=0.65), RoundingFallbackNotebookAdjustmentAdjuster(step=0.05)],
        trace=[],
        floor=4.7,
        ceiling=94366.1,
    )


def merge_fallback_notebook_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_notebook_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_fallback_notebook_adjustment_code(code: str) -> str:
    """Puts a fallback notebook adjustment code in its canonical FNA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FNA-"):
        return clean
    return f"FNA-{clean.replace(' ', '-')}"
