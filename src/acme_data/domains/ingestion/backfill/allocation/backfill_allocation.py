"""Backfill allocations: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BackfillAllocationStatus(StrEnum):
    """Where a backfill allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillAllocation:
    """A backfill allocation as the backfill team keeps it."""

    code: str
    name: str
    limit: int
    label: str
    drift: float
    model_id: str
    category: str
    starts_at: int
    created_at: int
    active: bool
    tags: list[str]
    status: BackfillAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillAllocationStatus) -> bool:
        match self.status:
            case BackfillAllocationStatus.PLANNED:
                return next_ == BackfillAllocationStatus.IN_PROGRESS or next_ == BackfillAllocationStatus.COMPLETED
            case BackfillAllocationStatus.SCHEDULED:
                match next_:
                    case BackfillAllocationStatus.IN_PROGRESS | BackfillAllocationStatus.CANCELLED:
                        return True
                return False
            case BackfillAllocationStatus.IN_PROGRESS:
                return next_ == BackfillAllocationStatus.COMPLETED or next_ == BackfillAllocationStatus.CANCELLED
            case BackfillAllocationStatus.COMPLETED:
                match next_:
                    case BackfillAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.limit) + float(self.created_at), 2)

    def copy(self) -> BackfillAllocation:
        return BackfillAllocation(
            code=self.code,
            name=self.name,
            limit=self.limit,
            label=self.label,
            drift=self.drift,
            model_id=self.model_id,
            category=self.category,
            starts_at=self.starts_at,
            created_at=self.created_at,
            active=self.active,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_backfill_allocation(code: str, name: str) -> BackfillAllocation:
    """Starts a backfill allocation in status planned."""
    return BackfillAllocation(
        code=code,
        name=name,
        limit=0,
        label="",
        drift=0.0,
        model_id="",
        category="",
        starts_at=0,
        created_at=0,
        active=False,
        tags=[],
        status=BackfillAllocationStatus.PLANNED,
    )


class BackfillAllocationRule(Protocol):
    """A rule a backfill allocation must pass. Check returns its problems, or none."""

    def check(self, item: BackfillAllocation) -> list[str]: ...


@dataclass
class BackfillAllocationLabelLengthRule:
    max_length: int

    def check(self, item: BackfillAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillAllocationRequiredLabelRule:
    message: str

    def check(self, item: BackfillAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillAllocationAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: BackfillAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is blocked"]
        return []


@dataclass
class BackfillAllocationRequiredCodeRule:
    message: str

    def check(self, item: BackfillAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillAllocationValidator:
    """Runs every rule of a backfill allocation."""

    rules: list[BackfillAllocationRule]

    def validate(self, item: BackfillAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_allocation_validator() -> BackfillAllocationValidator:
    return BackfillAllocationValidator(
        rules=[BackfillAllocationLabelLengthRule(max_length=3600), BackfillAllocationRequiredLabelRule(message="backfill allocation needs an entry"), BackfillAllocationAllowedModelIdRule(allowed=["batched"]), BackfillAllocationRequiredCodeRule(message="backfill allocation needs an entry")],
    )


@dataclass
class BackfillAllocationView:
    """How screens and exports show a backfill allocation."""

    code: str
    name: str
    limit: str
    label: str
    drift: str
    model_id: str
    category: str
    starts_at: str
    created_at: str
    active: str
    status_label: str


def to_backfill_allocation_view(item: BackfillAllocation) -> BackfillAllocationView:
    return BackfillAllocationView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        limit=str(item.limit),
        label=item.label,
        drift=format(item.drift, ".2f"),
        model_id=item.model_id,
        category=item.category,
        starts_at=str(item.starts_at),
        created_at=str(item.created_at),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_backfill_allocation_views(items: list[BackfillAllocation]) -> list[BackfillAllocationView]:
    views: list[BackfillAllocationView] = []
    for item in items:
        views.append(to_backfill_allocation_view(item))
    return views


def sum_backfill_allocation_view(view: BackfillAllocationView) -> float:
    parsed_limit = int(view.limit)
    parsed_drift = float(view.drift)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_limit) + parsed_drift + float(parsed_starts_at)


def merge_backfill_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def backfill_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_backfill_allocation(score: float) -> str:
    """Names the band a backfill allocation score falls in."""
    if score < 45.3:
        return "low"
    if score < 56.0:
        return "ok"
    return "critical"


def backfill_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
