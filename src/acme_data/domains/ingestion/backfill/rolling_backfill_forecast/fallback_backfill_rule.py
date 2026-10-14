"""Fallback backfill rules: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackBackfillRuleStatus(StrEnum):
    """Where a fallback backfill rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackBackfillRule:
    """A fallback backfill rule as the backfill team keeps it."""

    code: str
    name: str
    capacity: int
    column: str
    ratio: float
    schema_version: int
    summary: str
    margin: float
    pinned: bool
    dataset_id: str
    ceiling: float
    status: FallbackBackfillRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBackfillRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackBackfillRuleStatus) -> bool:
        match self.status:
            case FallbackBackfillRuleStatus.DRAFT:
                return next_ == FallbackBackfillRuleStatus.ACTIVE or next_ == FallbackBackfillRuleStatus.SUSPENDED
            case FallbackBackfillRuleStatus.PENDING:
                return next_ == FallbackBackfillRuleStatus.SUSPENDED or next_ == FallbackBackfillRuleStatus.CLOSED
            case FallbackBackfillRuleStatus.ACTIVE:
                return next_ == FallbackBackfillRuleStatus.SUSPENDED or next_ == FallbackBackfillRuleStatus.CLOSED
            case FallbackBackfillRuleStatus.SUSPENDED:
                match next_:
                    case FallbackBackfillRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBackfillRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback backfill rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(self.ceiling - self.ratio, 2)

    def copy(self) -> FallbackBackfillRule:
        return FallbackBackfillRule(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            column=self.column,
            ratio=self.ratio,
            schema_version=self.schema_version,
            summary=self.summary,
            margin=self.margin,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_backfill_rule(code: str, name: str) -> FallbackBackfillRule:
    """Starts a fallback backfill rule in status draft."""
    return FallbackBackfillRule(
        code=code,
        name=name,
        capacity=0,
        column="",
        ratio=0.0,
        schema_version=0,
        summary="",
        margin=0.0,
        pinned=False,
        dataset_id="",
        ceiling=0.0,
        status=FallbackBackfillRuleStatus.DRAFT,
    )


class FallbackBackfillRuleRule(Protocol):
    """A rule a fallback backfill rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBackfillRule) -> list[str]: ...


@dataclass
class FallbackBackfillRuleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillRuleRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackBackfillRule) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBackfillRuleRequiredColumnRule:
    message: str

    def check(self, item: FallbackBackfillRule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBackfillRuleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackBackfillRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackBackfillRuleRequiredNameRule:
    message: str

    def check(self, item: FallbackBackfillRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBackfillRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackBackfillRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class FallbackBackfillRuleValidator:
    """Runs every rule of a fallback backfill rule."""

    rules: list[FallbackBackfillRuleRule]

    def validate(self, item: FallbackBackfillRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackBackfillRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBackfillRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_backfill_rule_validator() -> FallbackBackfillRuleValidator:
    return FallbackBackfillRuleValidator(
        rules=[FallbackBackfillRuleCodeLengthRule(max_length=1000), FallbackBackfillRuleRatioRangeRule(min=0.2, max=897.7), FallbackBackfillRuleRequiredColumnRule(message="fallback backfill rule needs a value"), FallbackBackfillRuleCodePrefixRule(prefix="ACM"), FallbackBackfillRuleRequiredNameRule(message="fallback backfill rule needs this field"), FallbackBackfillRuleAllowedCodeRule(allowed=["legacy", "default"])],
    )


def fallback_backfill_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_backfill_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_backfill_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
