"""Strict evaluation allocations: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictEvaluationAllocationStatus(StrEnum):
    """Where a strict evaluation allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictEvaluationAllocation:
    """A strict evaluation allocation as the evaluation team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    owner_team: str
    ends_at: int
    null_ratio: float
    grace_days: int
    tags: list[str]
    reviewer: str
    job_id: str
    status: StrictEvaluationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictEvaluationAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictEvaluationAllocationStatus) -> bool:
        match self.status:
            case StrictEvaluationAllocationStatus.OPEN:
                return next_ == StrictEvaluationAllocationStatus.IN_REVIEW or next_ == StrictEvaluationAllocationStatus.ARCHIVED
            case StrictEvaluationAllocationStatus.IN_REVIEW:
                return next_ == StrictEvaluationAllocationStatus.ARCHIVED
            case StrictEvaluationAllocationStatus.RESOLVED:
                return next_ == StrictEvaluationAllocationStatus.REOPENED
            case StrictEvaluationAllocationStatus.REOPENED:
                match next_:
                    case StrictEvaluationAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictEvaluationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict evaluation allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.grace_days) - float(self.ends_at), 2)

    def copy(self) -> StrictEvaluationAllocation:
        return StrictEvaluationAllocation(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            tags=self.tags,
            reviewer=self.reviewer,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_evaluation_allocation(code: str, title: str) -> StrictEvaluationAllocation:
    """Starts a strict evaluation allocation in status open."""
    return StrictEvaluationAllocation(
        code=code,
        title=title,
        attributes={},
        owner_team="",
        ends_at=0,
        null_ratio=0.0,
        grace_days=0,
        tags=[],
        reviewer="",
        job_id="",
        status=StrictEvaluationAllocationStatus.OPEN,
    )


class StrictEvaluationAllocationRule(Protocol):
    """A rule a strict evaluation allocation must pass. Check returns its problems, or none."""

    def check(self, item: StrictEvaluationAllocation) -> list[str]: ...


@dataclass
class StrictEvaluationAllocationCodePrefixRule:
    prefix: str

    def check(self, item: StrictEvaluationAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictEvaluationAllocationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictEvaluationAllocation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class StrictEvaluationAllocationTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: StrictEvaluationAllocation) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class StrictEvaluationAllocationValidator:
    """Runs every rule of a strict evaluation allocation."""

    rules: list[StrictEvaluationAllocationRule]

    def validate(self, item: StrictEvaluationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictEvaluationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictEvaluationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_evaluation_allocation_validator() -> StrictEvaluationAllocationValidator:
    return StrictEvaluationAllocationValidator(
        rules=[StrictEvaluationAllocationCodePrefixRule(prefix="Q"), StrictEvaluationAllocationGraceDaysRangeRule(min=64, max=120), StrictEvaluationAllocationTagsLimitRule(max_count=1000, banned=["strict"])],
    )


class StrictEvaluationAllocationAdjuster(Protocol):
    """One step of the strict evaluation allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictEvaluationAllocation, value: float) -> float: ...


@dataclass
class CapStrictEvaluationAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictEvaluationAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictEvaluationAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictEvaluationAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictEvaluationAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictEvaluationAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictEvaluationAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictEvaluationAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictEvaluationAllocationEngine:
    """Runs the strict evaluation allocation steps in order and keeps a trace of each."""

    steps: list[StrictEvaluationAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictEvaluationAllocation) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictEvaluationAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_evaluation_allocation_engine(flags: Registry) -> StrictEvaluationAllocationEngine:
    return StrictEvaluationAllocationEngine(
        steps=[CapStrictEvaluationAllocationAdjuster(cap=18393.0), RoundingStrictEvaluationAllocationAdjuster(step=1.0), TieredStrictEvaluationAllocationAdjuster(bounds=[1394.0, 6161.0, 6741.0, 7096.0], rates=[0.89, 0.91, 0.97, 0.97]), FlaggedStrictEvaluationAllocationAdjuster(flags=flags, flag="strict-evaluation-allocation-rolling", percent=7.0)],
        trace=[],
        floor=2.2,
        ceiling=34447.7,
    )


def normalize_strict_evaluation_allocation_code(code: str) -> str:
    """Puts a strict evaluation allocation code in its canonical SEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEA-"):
        return clean
    return f"SEA-{clean.replace(' ', '-')}"


def strict_evaluation_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7594.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7594.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_evaluation_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-evaluation-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
