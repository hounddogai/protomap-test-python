"""Masking rule allocations: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class MaskingRuleAllocationStatus(StrEnum):
    """Where a masking rule allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MaskingRuleAllocation:
    """One masking rule allocation, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    quantity: int
    drift: float
    status: MaskingRuleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleAllocationStatus) -> bool:
        match self.status:
            case MaskingRuleAllocationStatus.PLANNED:
                return next_ == MaskingRuleAllocationStatus.CANCELLED
            case MaskingRuleAllocationStatus.SCHEDULED:
                return next_ == MaskingRuleAllocationStatus.COMPLETED or next_ == MaskingRuleAllocationStatus.CANCELLED
            case MaskingRuleAllocationStatus.IN_PROGRESS:
                return next_ == MaskingRuleAllocationStatus.COMPLETED or next_ == MaskingRuleAllocationStatus.CANCELLED
            case MaskingRuleAllocationStatus.COMPLETED:
                return next_ == MaskingRuleAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: MaskingRuleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'masking rule allocation'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.quantity) * float(self.grace_days), 2)

    def copy(self) -> MaskingRuleAllocation:
        return MaskingRuleAllocation(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            quantity=self.quantity,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_allocation(code: str, title: str) -> MaskingRuleAllocation:
    """Starts a masking rule allocation in status planned."""
    return MaskingRuleAllocation(
        code=code,
        title=title,
        grace_days=0,
        quantity=0,
        drift=0.0,
        status=MaskingRuleAllocationStatus.PLANNED,
    )


class MaskingRuleAllocationRule(Protocol):
    """A rule a masking rule allocation must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleAllocation) -> list[str]: ...


@dataclass
class MaskingRuleAllocationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: MaskingRuleAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class MaskingRuleAllocationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleAllocation) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleAllocationCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleAllocationValidator:
    """Runs every rule of a masking rule allocation."""

    rules: list[MaskingRuleAllocationRule]

    def validate(self, item: MaskingRuleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_allocation_validator() -> MaskingRuleAllocationValidator:
    return MaskingRuleAllocationValidator(
        rules=[MaskingRuleAllocationAllowedTitleRule(allowed=[]), MaskingRuleAllocationQuantityRangeRule(min=16, max=16), MaskingRuleAllocationCodeLengthRule(max_length=86400)],
    )


@dataclass
class MaskingRuleAllocationView:
    """How screens and exports show a masking rule allocation."""

    code: str
    title: str
    grace_days: str
    quantity_text: str
    drift: str
    status_label: str


def to_masking_rule_allocation_view(item: MaskingRuleAllocation) -> MaskingRuleAllocationView:
    return MaskingRuleAllocationView(
        code=item.code,
        title=truncate(item.title, 120),
        grace_days=str(item.grace_days),
        quantity_text=str(item.quantity),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_allocation_views(items: list[MaskingRuleAllocation]) -> list[MaskingRuleAllocationView]:
    views: list[MaskingRuleAllocationView] = []
    for item in items:
        views.append(to_masking_rule_allocation_view(item))
    return views


def sum_masking_rule_allocation_view(view: MaskingRuleAllocationView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_quantity = int(view.quantity_text)
    parsed_drift = float(view.drift)
    return float(parsed_grace_days) + float(parsed_quantity) + parsed_drift


def masking_rule_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82223.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82223.0:
            break
        spent += amount
        accepted += 1
    return accepted


def masking_rule_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
