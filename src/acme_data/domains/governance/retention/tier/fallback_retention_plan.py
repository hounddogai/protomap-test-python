"""Fallback retention plans: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackRetentionPlanStatus(StrEnum):
    """Where a fallback retention plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackRetentionPlan:
    """The record of a fallback retention plan and its current status."""

    code: str
    label: str
    created_at: int
    batch_size: int
    updated_at: int
    schema_version: int
    rate: float
    revision: int
    checksum: str
    attributes: dict[str, str]
    maximum: float
    status: FallbackRetentionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRetentionPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackRetentionPlanStatus) -> bool:
        match self.status:
            case FallbackRetentionPlanStatus.PROPOSED:
                match next_:
                    case FallbackRetentionPlanStatus.APPROVED | FallbackRetentionPlanStatus.REJECTED:
                        return True
                return False
            case FallbackRetentionPlanStatus.APPROVED:
                return next_ == FallbackRetentionPlanStatus.REJECTED or next_ == FallbackRetentionPlanStatus.WITHDRAWN
            case FallbackRetentionPlanStatus.REJECTED:
                return next_ == FallbackRetentionPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackRetentionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback retention plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.updated_at) - float(self.batch_size), 2)

    def copy(self) -> FallbackRetentionPlan:
        return FallbackRetentionPlan(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            rate=self.rate,
            revision=self.revision,
            checksum=self.checksum,
            attributes=self.attributes,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_retention_plan(code: str, label: str) -> FallbackRetentionPlan:
    """Starts a fallback retention plan in status proposed."""
    return FallbackRetentionPlan(
        code=code,
        label=label,
        created_at=0,
        batch_size=0,
        updated_at=0,
        schema_version=0,
        rate=0.0,
        revision=0,
        checksum="",
        attributes={},
        maximum=0.0,
        status=FallbackRetentionPlanStatus.PROPOSED,
    )


class FallbackRetentionPlanRule(Protocol):
    """A rule a fallback retention plan must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRetentionPlan) -> list[str]: ...


@dataclass
class FallbackRetentionPlanRequiredChecksumRule:
    message: str

    def check(self, item: FallbackRetentionPlan) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRetentionPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRetentionPlan) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRetentionPlanCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRetentionPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRetentionPlanSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRetentionPlan) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class FallbackRetentionPlanChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackRetentionPlan) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRetentionPlanRequiredLabelRule:
    message: str

    def check(self, item: FallbackRetentionPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRetentionPlanValidator:
    """Runs every rule of a fallback retention plan."""

    rules: list[FallbackRetentionPlanRule]

    def validate(self, item: FallbackRetentionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRetentionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRetentionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_retention_plan_validator() -> FallbackRetentionPlanValidator:
    return FallbackRetentionPlanValidator(
        rules=[FallbackRetentionPlanRequiredChecksumRule(message="fallback retention plan needs a value"), FallbackRetentionPlanBatchSizeRangeRule(min=1000, max=3600), FallbackRetentionPlanCodeLengthRule(max_length=32), FallbackRetentionPlanSchemaVersionRangeRule(min=16, max=16), FallbackRetentionPlanChecksumLengthRule(max_length=1000), FallbackRetentionPlanRequiredLabelRule(message="fallback retention plan needs a value")],
    )


class FallbackRetentionPlanStep(Protocol):
    """One step of the fallback retention plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float: ...


@dataclass
class CapFallbackRetentionPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackRetentionPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackRetentionPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackRetentionPlanUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class MinimumFallbackRetentionPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelFallbackRetentionPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackRetentionPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackRetentionPlanEngine:
    """Runs the fallback retention plan steps in order and keeps a trace of each."""

    steps: list[FallbackRetentionPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackRetentionPlan) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRetentionPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_retention_plan_engine(flags: Registry) -> FallbackRetentionPlanEngine:
    return FallbackRetentionPlanEngine(
        steps=[CapFallbackRetentionPlanAdjuster(cap=49482.0), FlaggedFallbackRetentionPlanAdjuster(flags=flags, flag="fallback-retention-plan-pending", percent=-2.9), RoundingFallbackRetentionPlanAdjuster(step=0.05), FallbackRetentionPlanUpdatedAtOffsetAdjuster(weight=0.12), MinimumFallbackRetentionPlanAdjuster(minimum=1.3), LabelFallbackRetentionPlanAdjuster(factors={"online": 1.15, "central": 0.75, "retail": 0.9})],
        trace=[],
        floor=1.9,
        ceiling=93873.2,
    )


def normalize_fallback_retention_plan_code(code: str) -> str:
    """Puts a fallback retention plan code in its canonical FRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRP-"):
        return clean
    return f"FRP-{clean.replace(' ', '-')}"


def fallback_retention_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33930.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33930.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_retention_plan(score: float) -> str:
    """Names the band a fallback retention plan score falls in."""
    if score < 10.0:
        return "watch"
    if score < 47.3:
        return "elevated"
    if score < 56.7:
        return "low"
    if score < 88.9:
        return "high"
    return "ok"


def merge_fallback_retention_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
