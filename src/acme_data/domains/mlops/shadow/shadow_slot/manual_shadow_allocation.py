"""Manual shadow allocations: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_score.adaptive_evaluation_threshold import (
    normalize_adaptive_evaluation_threshold_code,
)
from acme_data.domains.mlops.evaluation.evaluation_score.default_evaluation_bundle import DefaultEvaluationBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualShadowAllocationStatus(StrEnum):
    """Where a manual shadow allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualShadowAllocation:
    """A manual shadow allocation as the shadow team keeps it."""

    code: str
    title: str
    weight: float
    pinned: bool
    margin: float
    channel: str
    expires_at: int
    status: ManualShadowAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualShadowAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualShadowAllocationStatus) -> bool:
        match self.status:
            case ManualShadowAllocationStatus.REQUESTED:
                match next_:
                    case ManualShadowAllocationStatus.GRANTED:
                        return True
                return False
            case ManualShadowAllocationStatus.GRANTED:
                match next_:
                    case ManualShadowAllocationStatus.EXPIRED:
                        return True
                return False
            case ManualShadowAllocationStatus.REVOKED:
                match next_:
                    case ManualShadowAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualShadowAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual shadow allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.weight + self.margin, 2)

    def copy(self) -> ManualShadowAllocation:
        return ManualShadowAllocation(
            code=self.code,
            title=self.title,
            weight=self.weight,
            pinned=self.pinned,
            margin=self.margin,
            channel=self.channel,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_shadow_allocation(code: str, title: str) -> ManualShadowAllocation:
    """Starts a manual shadow allocation in status requested."""
    return ManualShadowAllocation(
        code=code,
        title=title,
        weight=0.0,
        pinned=False,
        margin=0.0,
        channel="",
        expires_at=0,
        status=ManualShadowAllocationStatus.REQUESTED,
    )


class ManualShadowAllocationRule(Protocol):
    """A rule a manual shadow allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualShadowAllocation) -> list[str]: ...


@dataclass
class ManualShadowAllocationMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualShadowAllocation) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualShadowAllocationExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualShadowAllocation) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualShadowAllocationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ManualShadowAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ManualShadowAllocationChannelLengthRule:
    max_length: int

    def check(self, item: ManualShadowAllocation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualShadowAllocationValidator:
    """Runs every rule of a manual shadow allocation."""

    rules: list[ManualShadowAllocationRule]

    def validate(self, item: ManualShadowAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualShadowAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualShadowAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_shadow_allocation_validator() -> ManualShadowAllocationValidator:
    return ManualShadowAllocationValidator(
        rules=[ManualShadowAllocationMarginRangeRule(min=5.1, max=813.1), ManualShadowAllocationExpiresAtRangeRule(min=64, max=80), ManualShadowAllocationAllowedTitleRule(allowed=["rolling"]), ManualShadowAllocationChannelLengthRule(max_length=64)],
    )


class ManualShadowAllocationFactor(Protocol):
    """One step of the manual shadow allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualShadowAllocation, value: float) -> float: ...


@dataclass
class PercentManualShadowAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualShadowAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedManualShadowAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualShadowAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualShadowAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualShadowAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualShadowAllocationEngine:
    """Runs the manual shadow allocation steps in order and keeps a trace of each."""

    steps: list[ManualShadowAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualShadowAllocation) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ManualShadowAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_shadow_allocation_engine(flags: Registry) -> ManualShadowAllocationEngine:
    return ManualShadowAllocationEngine(
        steps=[PercentManualShadowAllocationAdjuster(percent=4.6), FlaggedManualShadowAllocationAdjuster(flags=flags, flag="manual-shadow-allocation-global", percent=-3.1), MinimumManualShadowAllocationAdjuster(minimum=42.9)],
        trace=[],
        floor=4.6,
        ceiling=76485.0,
    )


@dataclass
class ManualShadowAllocationView:
    """How screens and exports show a manual shadow allocation."""

    code: str
    title: str
    weight: str
    pinned_text: str
    margin: str
    channel: str
    expires_at: str
    status_label: str


def to_manual_shadow_allocation_view(item: ManualShadowAllocation) -> ManualShadowAllocationView:
    return ManualShadowAllocationView(
        code=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        pinned_text=f"{item.pinned}",
        margin=format(item.margin, ".2f"),
        channel=item.channel,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_shadow_allocation_views(items: list[ManualShadowAllocation]) -> list[ManualShadowAllocationView]:
    views: list[ManualShadowAllocationView] = []
    for item in items:
        views.append(to_manual_shadow_allocation_view(item))
    return views


def sum_manual_shadow_allocation_view(view: ManualShadowAllocationView) -> float:
    parsed_weight = float(view.weight)
    parsed_margin = float(view.margin)
    parsed_expires_at = int(view.expires_at)
    return parsed_weight + parsed_margin + float(parsed_expires_at)


@dataclass
class ManualShadowAllocationReport:
    """Totals of manual shadow allocations by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_manual_shadow_allocation_report(
    title: str,
    items: list[ManualShadowAllocation],
    clock: Clock,
) -> ManualShadowAllocationReport:
    groups: dict[str, list[ManualShadowAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualShadowAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ManualShadowAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_shadow_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_shadow_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55821.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55821.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_evaluation_bundles_for_allocation(items: list[DefaultEvaluationBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_manual_shadow_allocations_from_bundle(
    items: list[DefaultEvaluationBundle],
) -> list[ManualShadowAllocation]:
    out: list[ManualShadowAllocation] = []
    for item in items:
        derived = new_manual_shadow_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_manual_shadow_allocation(item: ManualShadowAllocation) -> str:
    return normalize_adaptive_evaluation_threshold_code(item.code)
