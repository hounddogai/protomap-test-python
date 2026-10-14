"""Capped tag policy items: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedTagPolicyItemStatus(StrEnum):
    """Where a capped tag policy item is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedTagPolicyItem:
    """One capped tag policy item, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    created_at: int
    attempts: int
    ceiling: float
    threshold: float
    label: str
    capacity: int
    column: str
    model_id: str
    status: CappedTagPolicyItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTagPolicyItemStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedTagPolicyItemStatus) -> bool:
        match self.status:
            case CappedTagPolicyItemStatus.IDLE:
                match next_:
                    case CappedTagPolicyItemStatus.DRAINING:
                        return True
                return False
            case CappedTagPolicyItemStatus.WARMING:
                match next_:
                    case CappedTagPolicyItemStatus.DRAINING | CappedTagPolicyItemStatus.STOPPED:
                        return True
                return False
            case CappedTagPolicyItemStatus.READY:
                match next_:
                    case CappedTagPolicyItemStatus.DRAINING:
                        return True
                return False
            case CappedTagPolicyItemStatus.DRAINING:
                return next_ == CappedTagPolicyItemStatus.STOPPED
        return False

    def move_to(self, next_: CappedTagPolicyItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped tag policy item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.created_at) + float(self.attempts), 2)

    def copy(self) -> CappedTagPolicyItem:
        return CappedTagPolicyItem(
            code=self.code,
            name=self.name,
            drift=self.drift,
            created_at=self.created_at,
            attempts=self.attempts,
            ceiling=self.ceiling,
            threshold=self.threshold,
            label=self.label,
            capacity=self.capacity,
            column=self.column,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_tag_policy_item(code: str, name: str) -> CappedTagPolicyItem:
    """Starts a capped tag policy item in status idle."""
    return CappedTagPolicyItem(
        code=code,
        name=name,
        drift=0.0,
        created_at=0,
        attempts=0,
        ceiling=0.0,
        threshold=0.0,
        label="",
        capacity=0,
        column="",
        model_id="",
        status=CappedTagPolicyItemStatus.IDLE,
    )


class CappedTagPolicyItemRule(Protocol):
    """A rule a capped tag policy item must pass. Check returns its problems, or none."""

    def check(self, item: CappedTagPolicyItem) -> list[str]: ...


@dataclass
class CappedTagPolicyItemRequiredColumnRule:
    message: str

    def check(self, item: CappedTagPolicyItem) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTagPolicyItemColumnLengthRule:
    max_length: int

    def check(self, item: CappedTagPolicyItem) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTagPolicyItemDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedTagPolicyItem) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class CappedTagPolicyItemRequiredCodeRule:
    message: str

    def check(self, item: CappedTagPolicyItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTagPolicyItemValidator:
    """Runs every rule of a capped tag policy item."""

    rules: list[CappedTagPolicyItemRule]

    def validate(self, item: CappedTagPolicyItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTagPolicyItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTagPolicyItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_tag_policy_item_validator() -> CappedTagPolicyItemValidator:
    return CappedTagPolicyItemValidator(
        rules=[CappedTagPolicyItemRequiredColumnRule(message="capped tag policy item needs this field"), CappedTagPolicyItemColumnLengthRule(max_length=64), CappedTagPolicyItemDriftRangeRule(min=6.9, max=1512.6), CappedTagPolicyItemRequiredCodeRule(message="capped tag policy item needs a value")],
    )


@dataclass
class CappedTagPolicyItemReport:
    """Totals of capped tag policy items by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_capped_tag_policy_item_report(
    title: str,
    items: list[CappedTagPolicyItem],
    clock: Clock,
) -> CappedTagPolicyItemReport:
    groups: dict[str, list[CappedTagPolicyItem]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedTagPolicyItem] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return CappedTagPolicyItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_tag_policy_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_tag_policy_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_capped_tag_policy_item(score: float) -> str:
    """Names the band a capped tag policy item score falls in."""
    if score < 2.2:
        return "minimal"
    if score < 69.4:
        return "high"
    if score < 82.4:
        return "low"
    return "medium"
