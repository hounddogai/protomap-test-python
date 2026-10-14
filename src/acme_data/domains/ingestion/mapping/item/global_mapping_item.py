"""Global mapping items: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalMappingItemStatus(StrEnum):
    """Where a global mapping item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalMappingItem:
    """A global mapping item as the mapping team keeps it."""

    code: str
    label: str
    margin: float
    archived: bool
    approved: bool
    active: bool
    attempts: int
    updated_at: int
    description: str
    score: float
    column: str
    status: GlobalMappingItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingItemStatus) -> bool:
        match self.status:
            case GlobalMappingItemStatus.OPEN:
                match next_:
                    case GlobalMappingItemStatus.IN_REVIEW | GlobalMappingItemStatus.REOPENED:
                        return True
                return False
            case GlobalMappingItemStatus.IN_REVIEW:
                return next_ == GlobalMappingItemStatus.REOPENED
            case GlobalMappingItemStatus.RESOLVED:
                return next_ == GlobalMappingItemStatus.REOPENED
            case GlobalMappingItemStatus.REOPENED:
                return next_ == GlobalMappingItemStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalMappingItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global mapping item'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.attempts) - self.margin, 2)

    def copy(self) -> GlobalMappingItem:
        return GlobalMappingItem(
            code=self.code,
            label=self.label,
            margin=self.margin,
            archived=self.archived,
            approved=self.approved,
            active=self.active,
            attempts=self.attempts,
            updated_at=self.updated_at,
            description=self.description,
            score=self.score,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_mapping_item(code: str, label: str) -> GlobalMappingItem:
    """Starts a global mapping item in status open."""
    return GlobalMappingItem(
        code=code,
        label=label,
        margin=0.0,
        archived=False,
        approved=False,
        active=False,
        attempts=0,
        updated_at=0,
        description="",
        score=0.0,
        column="",
        status=GlobalMappingItemStatus.OPEN,
    )


class GlobalMappingItemRule(Protocol):
    """A rule a global mapping item must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMappingItem) -> list[str]: ...


@dataclass
class GlobalMappingItemCodeLengthRule:
    max_length: int

    def check(self, item: GlobalMappingItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingItemMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMappingItem) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMappingItemScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMappingItem) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMappingItemDescriptionLengthRule:
    max_length: int

    def check(self, item: GlobalMappingItem) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingItemRequiredDescriptionRule:
    message: str

    def check(self, item: GlobalMappingItem) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingItemValidator:
    """Runs every rule of a global mapping item."""

    rules: list[GlobalMappingItemRule]

    def validate(self, item: GlobalMappingItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMappingItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMappingItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_mapping_item_validator() -> GlobalMappingItemValidator:
    return GlobalMappingItemValidator(
        rules=[GlobalMappingItemCodeLengthRule(max_length=32), GlobalMappingItemMarginRangeRule(min=2.2, max=2887.3), GlobalMappingItemScoreRangeRule(min=7.3, max=1915.4), GlobalMappingItemDescriptionLengthRule(max_length=86400), GlobalMappingItemRequiredDescriptionRule(message="global mapping item needs a value")],
    )


class GlobalMappingItemAdjuster(Protocol):
    """One step of the global mapping item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMappingItem, value: float) -> float: ...


@dataclass
class MinimumGlobalMappingItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalMappingItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalMappingItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalMappingItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalMappingItemMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: GlobalMappingItem, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class GlobalMappingItemEngine:
    """Runs the global mapping item steps in order and keeps a trace of each."""

    steps: list[GlobalMappingItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalMappingItem) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[GlobalMappingItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_mapping_item_engine() -> GlobalMappingItemEngine:
    return GlobalMappingItemEngine(
        steps=[MinimumGlobalMappingItemAdjuster(minimum=32.1), TieredGlobalMappingItemAdjuster(bounds=[1710.0, 5169.0, 6928.0], rates=[1.17, 1.05, 0.93]), GlobalMappingItemMarginOffsetAdjuster(weight=0.05)],
        trace=[],
        floor=2.8,
        ceiling=98474.4,
    )


def probe_global_mapping_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-mapping-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_mapping_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
