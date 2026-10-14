"""Primary topic claims: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class PrimaryTopicClaimStatus(StrEnum):
    """Where a primary topic claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryTopicClaim:
    """One primary topic claim, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    unit: str
    partition: str
    score: float
    status: PrimaryTopicClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTopicClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryTopicClaimStatus) -> bool:
        match self.status:
            case PrimaryTopicClaimStatus.PROPOSED:
                match next_:
                    case PrimaryTopicClaimStatus.APPROVED:
                        return True
                return False
            case PrimaryTopicClaimStatus.APPROVED:
                return next_ == PrimaryTopicClaimStatus.WITHDRAWN
            case PrimaryTopicClaimStatus.REJECTED:
                return next_ == PrimaryTopicClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryTopicClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary topic claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryTopicClaim:
        return PrimaryTopicClaim(
            code=self.code,
            name=self.name,
            column=self.column,
            unit=self.unit,
            partition=self.partition,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_topic_claim(code: str, name: str) -> PrimaryTopicClaim:
    """Starts a primary topic claim in status proposed."""
    return PrimaryTopicClaim(
        code=code,
        name=name,
        column="",
        unit="",
        partition="",
        score=0.0,
        status=PrimaryTopicClaimStatus.PROPOSED,
    )


class PrimaryTopicClaimRule(Protocol):
    """A rule a primary topic claim must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTopicClaim) -> list[str]: ...


@dataclass
class PrimaryTopicClaimAllowedNameRule:
    allowed: list[str]

    def check(self, item: PrimaryTopicClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class PrimaryTopicClaimColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryTopicClaim) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTopicClaimCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryTopicClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryTopicClaimRequiredNameRule:
    message: str

    def check(self, item: PrimaryTopicClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTopicClaimNameLengthRule:
    max_length: int

    def check(self, item: PrimaryTopicClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTopicClaimRequiredUnitRule:
    message: str

    def check(self, item: PrimaryTopicClaim) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTopicClaimValidator:
    """Runs every rule of a primary topic claim."""

    rules: list[PrimaryTopicClaimRule]

    def validate(self, item: PrimaryTopicClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTopicClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTopicClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_topic_claim_validator() -> PrimaryTopicClaimValidator:
    return PrimaryTopicClaimValidator(
        rules=[PrimaryTopicClaimAllowedNameRule(allowed=["fallback"]), PrimaryTopicClaimColumnLengthRule(max_length=80), PrimaryTopicClaimCodePrefixRule(prefix="X"), PrimaryTopicClaimRequiredNameRule(message="primary topic claim needs this field"), PrimaryTopicClaimNameLengthRule(max_length=64), PrimaryTopicClaimRequiredUnitRule(message="primary topic claim needs this field")],
    )


class PrimaryTopicClaimStep(Protocol):
    """One step of the primary topic claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTopicClaim, value: float) -> float: ...


@dataclass
class PrimaryTopicClaimScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryTopicClaim, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumPrimaryTopicClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryTopicClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryTopicClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTopicClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitPrimaryTopicClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PrimaryTopicClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryTopicClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryTopicClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryTopicClaimEngine:
    """Runs the primary topic claim steps in order and keeps a trace of each."""

    steps: list[PrimaryTopicClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryTopicClaim) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryTopicClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_topic_claim_engine(flags: Registry) -> PrimaryTopicClaimEngine:
    return PrimaryTopicClaimEngine(
        steps=[PrimaryTopicClaimScoreOffsetAdjuster(weight=0.54), MinimumPrimaryTopicClaimAdjuster(minimum=33.3), TieredPrimaryTopicClaimAdjuster(bounds=[4467.0, 7962.0], rates=[0.8, 0.88]), UnitPrimaryTopicClaimAdjuster(factors={"retail": 1.23}), FlaggedPrimaryTopicClaimAdjuster(flags=flags, flag="primary-topic-claim-fallback", percent=-1.6)],
        trace=[],
        floor=2.4,
        ceiling=59867.5,
    )


def primary_topic_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_topic_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_topic_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def primary_topic_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24867.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24867.0:
            break
        spent += amount
        accepted += 1
    return accepted
