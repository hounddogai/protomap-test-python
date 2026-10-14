"""Default purpose batches: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.estimate.masking_rule_estimate import MaskingRuleEstimate
from acme_data.domains.governance.masking_rule.estimate.masking_rule_ledger import classify_masking_rule_ledger
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DefaultPurposeBatchStatus(StrEnum):
    """Where a default purpose batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultPurposeBatch:
    """A default purpose batch. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    capacity: int
    version: int
    threshold: float
    grace_days: int
    freshness_hours: int
    created_at: int
    status: DefaultPurposeBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPurposeBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultPurposeBatchStatus) -> bool:
        match self.status:
            case DefaultPurposeBatchStatus.CREATED:
                match next_:
                    case DefaultPurposeBatchStatus.VALIDATED | DefaultPurposeBatchStatus.RETIRED:
                        return True
                return False
            case DefaultPurposeBatchStatus.VALIDATED:
                match next_:
                    case DefaultPurposeBatchStatus.PUBLISHED:
                        return True
                return False
            case DefaultPurposeBatchStatus.PUBLISHED:
                return next_ == DefaultPurposeBatchStatus.RETIRED
        return False

    def move_to(self, next_: DefaultPurposeBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default purpose batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(float(self.freshness_hours) * self.threshold, 2)

    def copy(self) -> DefaultPurposeBatch:
        return DefaultPurposeBatch(
            code=self.code,
            name=self.name,
            weight=self.weight,
            capacity=self.capacity,
            version=self.version,
            threshold=self.threshold,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_purpose_batch(code: str, name: str) -> DefaultPurposeBatch:
    """Starts a default purpose batch in status created."""
    return DefaultPurposeBatch(
        code=code,
        name=name,
        weight=0.0,
        capacity=0,
        version=0,
        threshold=0.0,
        grace_days=0,
        freshness_hours=0,
        created_at=0,
        status=DefaultPurposeBatchStatus.CREATED,
    )


class DefaultPurposeBatchRule(Protocol):
    """A rule a default purpose batch must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPurposeBatch) -> list[str]: ...


@dataclass
class DefaultPurposeBatchVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultPurposeBatch) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposeBatchCodePrefixRule:
    prefix: str

    def check(self, item: DefaultPurposeBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultPurposeBatchCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPurposeBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposeBatchNameLengthRule:
    max_length: int

    def check(self, item: DefaultPurposeBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposeBatchWeightRangeRule:
    min: float
    max: float

    def check(self, item: DefaultPurposeBatch) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposeBatchRequiredNameRule:
    message: str

    def check(self, item: DefaultPurposeBatch) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposeBatchValidator:
    """Runs every rule of a default purpose batch."""

    rules: list[DefaultPurposeBatchRule]

    def validate(self, item: DefaultPurposeBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultPurposeBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPurposeBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_purpose_batch_validator() -> DefaultPurposeBatchValidator:
    return DefaultPurposeBatchValidator(
        rules=[DefaultPurposeBatchVersionRangeRule(min=16, max=1000), DefaultPurposeBatchCodePrefixRule(prefix="OPS"), DefaultPurposeBatchCodeLengthRule(max_length=120), DefaultPurposeBatchNameLengthRule(max_length=64), DefaultPurposeBatchWeightRangeRule(min=5.8, max=684.0), DefaultPurposeBatchRequiredNameRule(message="default purpose batch needs this field")],
    )


class DefaultPurposeBatchAdjuster(Protocol):
    """One step of the default purpose batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPurposeBatch, value: float) -> float: ...


@dataclass
class MinimumDefaultPurposeBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultPurposeBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultPurposeBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultPurposeBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultPurposeBatchCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DefaultPurposeBatch, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class TieredDefaultPurposeBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultPurposeBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultPurposeBatchEngine:
    """Runs the default purpose batch steps in order and keeps a trace of each."""

    steps: list[DefaultPurposeBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultPurposeBatch) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[DefaultPurposeBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_purpose_batch_engine() -> DefaultPurposeBatchEngine:
    return DefaultPurposeBatchEngine(
        steps=[MinimumDefaultPurposeBatchAdjuster(minimum=8.8), PercentDefaultPurposeBatchAdjuster(percent=21.9), DefaultPurposeBatchCreatedAtOffsetAdjuster(weight=1.61), TieredDefaultPurposeBatchAdjuster(bounds=[1371.0, 4276.0, 9037.0, 9462.0], rates=[1.07, 0.92, 1.06, 1.0])],
        trace=[],
        floor=2.8,
        ceiling=59542.5,
    )


def default_purpose_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_purpose_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_masking_rule_estimates_for_batch(items: list[MaskingRuleEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_default_purpose_batches_from_estimate(items: list[MaskingRuleEstimate]) -> list[DefaultPurposeBatch]:
    out: list[DefaultPurposeBatch] = []
    for item in items:
        derived = new_default_purpose_batch(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_default_purpose_batch(item: DefaultPurposeBatch) -> str:
    return classify_masking_rule_ledger(item.net_load())
