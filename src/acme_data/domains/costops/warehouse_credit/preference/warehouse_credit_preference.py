"""Warehouse credit preferences: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_baseline import (
    classify_warehouse_credit_baseline,
)
from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_review import WarehouseCreditReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditPreferenceStatus(StrEnum):
    """Where a warehouse credit preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditPreference:
    """A warehouse credit preference as the warehouse credit team keeps it."""

    code: str
    name: str
    maximum: float
    accuracy: float
    tags: list[str]
    expires_at: int
    revision: int
    created_at: int
    batch_size: int
    freshness_hours: int
    weight: float
    status: WarehouseCreditPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditPreferenceStatus) -> bool:
        match self.status:
            case WarehouseCreditPreferenceStatus.DRAFT:
                match next_:
                    case WarehouseCreditPreferenceStatus.PENDING | WarehouseCreditPreferenceStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditPreferenceStatus.PENDING:
                match next_:
                    case WarehouseCreditPreferenceStatus.SUSPENDED | WarehouseCreditPreferenceStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditPreferenceStatus.ACTIVE:
                match next_:
                    case WarehouseCreditPreferenceStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditPreferenceStatus.SUSPENDED:
                match next_:
                    case WarehouseCreditPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'warehouse credit preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.maximum + float(self.expires_at), 2)

    def copy(self) -> WarehouseCreditPreference:
        return WarehouseCreditPreference(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            accuracy=self.accuracy,
            tags=self.tags,
            expires_at=self.expires_at,
            revision=self.revision,
            created_at=self.created_at,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_warehouse_credit_preference(code: str, name: str) -> WarehouseCreditPreference:
    """Starts a warehouse credit preference in status draft."""
    return WarehouseCreditPreference(
        code=code,
        name=name,
        maximum=0.0,
        accuracy=0.0,
        tags=[],
        expires_at=0,
        revision=0,
        created_at=0,
        batch_size=0,
        freshness_hours=0,
        weight=0.0,
        status=WarehouseCreditPreferenceStatus.DRAFT,
    )


class WarehouseCreditPreferenceRule(Protocol):
    """A rule a warehouse credit preference must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditPreference) -> list[str]: ...


@dataclass
class WarehouseCreditPreferenceRequiredNameRule:
    message: str

    def check(self, item: WarehouseCreditPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class WarehouseCreditPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: WarehouseCreditPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class WarehouseCreditPreferenceRevisionRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditPreference) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditPreferenceValidator:
    """Runs every rule of a warehouse credit preference."""

    rules: list[WarehouseCreditPreferenceRule]

    def validate(self, item: WarehouseCreditPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_preference_validator() -> WarehouseCreditPreferenceValidator:
    return WarehouseCreditPreferenceValidator(
        rules=[WarehouseCreditPreferenceRequiredNameRule(message="warehouse credit preference needs a value"), WarehouseCreditPreferenceAllowedCodeRule(allowed=["seasonal", "weighted"]), WarehouseCreditPreferenceTagsLimitRule(max_count=86400, banned=["pending"]), WarehouseCreditPreferenceRevisionRangeRule(min=80, max=1000)],
    )


@dataclass
class WarehouseCreditPreferenceReport:
    """Totals of warehouse credit preferences by name."""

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


def build_warehouse_credit_preference_report(
    title: str,
    items: list[WarehouseCreditPreference],
    clock: Clock,
) -> WarehouseCreditPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_warehouse_credit_preference_code(code: str) -> str:
    """Puts a warehouse credit preference code in its canonical WCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCP-"):
        return clean
    return f"WCP-{clean.replace(' ', '-')}"


def warehouse_credit_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def warehouse_credit_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_warehouse_credit_reviews_for_preference(items: list[WarehouseCreditReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_warehouse_credit_preferences_from_review(
    items: list[WarehouseCreditReview],
) -> list[WarehouseCreditPreference]:
    out: list[WarehouseCreditPreference] = []
    for item in items:
        derived = new_warehouse_credit_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_warehouse_credit_preference(item: WarehouseCreditPreference) -> str:
    return classify_warehouse_credit_baseline(item.weighted_value())
