"""Lenient storage tier adjustments: the record, its validation rules, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_digest.batched_idle_cluster_digest import (
    normalize_batched_idle_cluster_digest_code,
)
from acme_data.domains.costops.idle_cluster.cluster_digest.idle_cluster_segment import IdleClusterSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientStorageTierAdjustmentStatus(StrEnum):
    """Where a lenient storage tier adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientStorageTierAdjustment:
    """A lenient storage tier adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    cost: float
    external_ref: str
    category: str
    status: LenientStorageTierAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStorageTierAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientStorageTierAdjustmentStatus) -> bool:
        match self.status:
            case LenientStorageTierAdjustmentStatus.PLANNED:
                match next_:
                    case LenientStorageTierAdjustmentStatus.CANCELLED:
                        return True
                return False
            case LenientStorageTierAdjustmentStatus.SCHEDULED:
                match next_:
                    case LenientStorageTierAdjustmentStatus.IN_PROGRESS:
                        return True
                return False
            case LenientStorageTierAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case LenientStorageTierAdjustmentStatus.CANCELLED:
                        return True
                return False
            case LenientStorageTierAdjustmentStatus.COMPLETED:
                match next_:
                    case LenientStorageTierAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientStorageTierAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient storage tier adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.cost + self.margin, 2)

    def copy(self) -> LenientStorageTierAdjustment:
        return LenientStorageTierAdjustment(
            code=self.code,
            name=self.name,
            margin=self.margin,
            cost=self.cost,
            external_ref=self.external_ref,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_storage_tier_adjustment(code: str, name: str) -> LenientStorageTierAdjustment:
    """Starts a lenient storage tier adjustment in status planned."""
    return LenientStorageTierAdjustment(
        code=code,
        name=name,
        margin=0.0,
        cost=0.0,
        external_ref="",
        category="",
        status=LenientStorageTierAdjustmentStatus.PLANNED,
    )


class LenientStorageTierAdjustmentRule(Protocol):
    """A rule a lenient storage tier adjustment must pass. Check returns its problems, or none."""

    def check(self, item: LenientStorageTierAdjustment) -> list[str]: ...


@dataclass
class LenientStorageTierAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientStorageTierAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientStorageTierAdjustmentRequiredNameRule:
    message: str

    def check(self, item: LenientStorageTierAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientStorageTierAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: LenientStorageTierAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStorageTierAdjustmentCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientStorageTierAdjustment) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LenientStorageTierAdjustmentValidator:
    """Runs every rule of a lenient storage tier adjustment."""

    rules: list[LenientStorageTierAdjustmentRule]

    def validate(self, item: LenientStorageTierAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientStorageTierAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientStorageTierAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_storage_tier_adjustment_validator() -> LenientStorageTierAdjustmentValidator:
    return LenientStorageTierAdjustmentValidator(
        rules=[LenientStorageTierAdjustmentCodePrefixRule(prefix="REF"), LenientStorageTierAdjustmentRequiredNameRule(message="lenient storage tier adjustment needs a value"), LenientStorageTierAdjustmentNameLengthRule(max_length=16), LenientStorageTierAdjustmentCostRangeRule(min=0.9, max=1099.5)],
    )


@dataclass
class LenientStorageTierAdjustmentView:
    """How screens and exports show a lenient storage tier adjustment."""

    code_text: str
    name: str
    margin: str
    cost: str
    external_ref: str
    category_text: str
    status_label: str


def to_lenient_storage_tier_adjustment_view(item: LenientStorageTierAdjustment) -> LenientStorageTierAdjustmentView:
    return LenientStorageTierAdjustmentView(
        code_text=item.code,
        name=truncate(item.name, 80),
        margin=format(item.margin, ".2f"),
        cost=format(item.cost, ".2f"),
        external_ref=item.external_ref,
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_storage_tier_adjustment_views(
    items: list[LenientStorageTierAdjustment],
) -> list[LenientStorageTierAdjustmentView]:
    views: list[LenientStorageTierAdjustmentView] = []
    for item in items:
        views.append(to_lenient_storage_tier_adjustment_view(item))
    return views


def sum_lenient_storage_tier_adjustment_view(view: LenientStorageTierAdjustmentView) -> float:
    parsed_margin = float(view.margin)
    parsed_cost = float(view.cost)
    return parsed_margin + parsed_cost


@dataclass
class LenientStorageTierAdjustmentReport:
    """Totals of lenient storage tier adjustments by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_lenient_storage_tier_adjustment_report(
    title: str,
    items: list[LenientStorageTierAdjustment],
    clock: Clock,
) -> LenientStorageTierAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientStorageTierAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_storage_tier_adjustment_code(code: str) -> str:
    """Puts a lenient storage tier adjustment code in its canonical LSTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSTA-"):
        return clean
    return f"LSTA-{clean.replace(' ', '-')}"


def lenient_storage_tier_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14812.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14812.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_storage_tier_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_lenient_storage_tier_adjustment(score: float) -> str:
    """Names the band a lenient storage tier adjustment score falls in."""
    if score < 49.4:
        return "minimal"
    if score < 78.4:
        return "ok"
    return "high"


def summarize_idle_cluster_segments_for_adjustment(items: list[IdleClusterSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_lenient_storage_tier_adjustments_from_segment(
    items: list[IdleClusterSegment],
) -> list[LenientStorageTierAdjustment]:
    out: list[LenientStorageTierAdjustment] = []
    for item in items:
        derived = new_lenient_storage_tier_adjustment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_lenient_storage_tier_adjustment(item: LenientStorageTierAdjustment) -> str:
    return normalize_batched_idle_cluster_digest_code(item.code)
