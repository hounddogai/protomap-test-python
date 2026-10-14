"""Batched masking rule overrides: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedMaskingRuleOverrideStatus(StrEnum):
    """Where a batched masking rule override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedMaskingRuleOverride:
    """The record of a batched masking rule override and its current status."""

    code: str
    title: str
    limit: int
    unit: str
    label: str
    duration_minutes: int
    cost: float
    owner_team: str
    updated_at: int
    status: BatchedMaskingRuleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMaskingRuleOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedMaskingRuleOverrideStatus) -> bool:
        match self.status:
            case BatchedMaskingRuleOverrideStatus.DRAFT:
                match next_:
                    case BatchedMaskingRuleOverrideStatus.ACTIVE | BatchedMaskingRuleOverrideStatus.SUSPENDED:
                        return True
                return False
            case BatchedMaskingRuleOverrideStatus.PENDING:
                match next_:
                    case BatchedMaskingRuleOverrideStatus.SUSPENDED:
                        return True
                return False
            case BatchedMaskingRuleOverrideStatus.ACTIVE:
                match next_:
                    case BatchedMaskingRuleOverrideStatus.SUSPENDED | BatchedMaskingRuleOverrideStatus.CLOSED:
                        return True
                return False
            case BatchedMaskingRuleOverrideStatus.SUSPENDED:
                return next_ == BatchedMaskingRuleOverrideStatus.CLOSED
        return False

    def move_to(self, next_: BatchedMaskingRuleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched masking rule override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched masking rule override'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.duration_minutes) + self.cost, 2)

    def copy(self) -> BatchedMaskingRuleOverride:
        return BatchedMaskingRuleOverride(
            code=self.code,
            title=self.title,
            limit=self.limit,
            unit=self.unit,
            label=self.label,
            duration_minutes=self.duration_minutes,
            cost=self.cost,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_masking_rule_override(code: str, title: str) -> BatchedMaskingRuleOverride:
    """Starts a batched masking rule override in status draft."""
    return BatchedMaskingRuleOverride(
        code=code,
        title=title,
        limit=0,
        unit="",
        label="",
        duration_minutes=0,
        cost=0.0,
        owner_team="",
        updated_at=0,
        status=BatchedMaskingRuleOverrideStatus.DRAFT,
    )


class BatchedMaskingRuleOverrideRule(Protocol):
    """A rule a batched masking rule override must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMaskingRuleOverride) -> list[str]: ...


@dataclass
class BatchedMaskingRuleOverrideLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMaskingRuleOverride) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BatchedMaskingRuleOverrideDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMaskingRuleOverride) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedMaskingRuleOverrideAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: BatchedMaskingRuleOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is unknown"]
        return []


@dataclass
class BatchedMaskingRuleOverrideUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMaskingRuleOverride) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class BatchedMaskingRuleOverrideValidator:
    """Runs every rule of a batched masking rule override."""

    rules: list[BatchedMaskingRuleOverrideRule]

    def validate(self, item: BatchedMaskingRuleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedMaskingRuleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMaskingRuleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_masking_rule_override_validator() -> BatchedMaskingRuleOverrideValidator:
    return BatchedMaskingRuleOverrideValidator(
        rules=[BatchedMaskingRuleOverrideLimitRangeRule(min=80, max=120), BatchedMaskingRuleOverrideDurationMinutesRangeRule(min=120, max=1000), BatchedMaskingRuleOverrideAllowedOwnerTeamRule(allowed=["tiered"]), BatchedMaskingRuleOverrideUpdatedAtRangeRule(min=32, max=64)],
    )


class BatchedMaskingRuleOverrideStep(Protocol):
    """One step of the batched masking rule override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMaskingRuleOverride, value: float) -> float: ...


@dataclass
class TieredBatchedMaskingRuleOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMaskingRuleOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedMaskingRuleOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMaskingRuleOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedMaskingRuleOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMaskingRuleOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedMaskingRuleOverrideUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: BatchedMaskingRuleOverride, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class BatchedMaskingRuleOverrideEngine:
    """Runs the batched masking rule override steps in order and keeps a trace of each."""

    steps: list[BatchedMaskingRuleOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMaskingRuleOverride) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BatchedMaskingRuleOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_masking_rule_override_engine() -> BatchedMaskingRuleOverrideEngine:
    return BatchedMaskingRuleOverrideEngine(
        steps=[TieredBatchedMaskingRuleOverrideAdjuster(bounds=[463.0, 747.0, 2641.0, 3102.0], rates=[1.17, 0.84, 0.84, 0.82]), MinimumBatchedMaskingRuleOverrideAdjuster(minimum=3.5), RoundingBatchedMaskingRuleOverrideAdjuster(step=0.5), BatchedMaskingRuleOverrideUpdatedAtOffsetAdjuster(weight=0.69)],
        trace=[],
        floor=3.4,
        ceiling=94806.0,
    )


@dataclass
class BatchedMaskingRuleOverrideView:
    """How screens and exports show a batched masking rule override."""

    code: str
    title: str
    limit: str
    unit: str
    label: str
    duration_minutes: str
    cost: str
    owner_team: str
    updated_at_text: str
    status_label: str


def to_batched_masking_rule_override_view(item: BatchedMaskingRuleOverride) -> BatchedMaskingRuleOverrideView:
    return BatchedMaskingRuleOverrideView(
        code=item.code,
        title=item.title,
        limit=str(item.limit),
        unit=item.unit,
        label=truncate(item.label, 120),
        duration_minutes=str(item.duration_minutes),
        cost=format(item.cost, ".2f"),
        owner_team=item.owner_team,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_masking_rule_override_views(
    items: list[BatchedMaskingRuleOverride],
) -> list[BatchedMaskingRuleOverrideView]:
    views: list[BatchedMaskingRuleOverrideView] = []
    for item in items:
        views.append(to_batched_masking_rule_override_view(item))
    return views


def sum_batched_masking_rule_override_view(view: BatchedMaskingRuleOverrideView) -> float:
    parsed_limit = int(view.limit)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_cost = float(view.cost)
    return float(parsed_limit) + float(parsed_duration_minutes) + parsed_cost


def probe_batched_masking_rule_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-masking-rule-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_masking_rule_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_masking_rule_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_batched_masking_rule_override_code(code: str) -> str:
    """Puts a batched masking rule override code in its canonical BMRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BMRO-"):
        return clean
    return f"BMRO-{clean.replace(' ', '-')}"
