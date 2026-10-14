"""Sync run variances: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.budget.cursor_budget import cursor_budget_weight
from acme_data.domains.ingestion.cursor.budget.fallback_cursor_variance import FallbackCursorVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunVarianceStatus(StrEnum):
    """Where a sync run variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunVariance:
    """The record of a sync run variance and its current status."""

    code: str
    label: str
    weight: float
    ends_at: int
    currency: str
    source: str
    sequence: int
    rate: float
    feature_name: str
    status: SyncRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunVarianceStatus) -> bool:
        match self.status:
            case SyncRunVarianceStatus.OPEN:
                match next_:
                    case SyncRunVarianceStatus.IN_REVIEW:
                        return True
                return False
            case SyncRunVarianceStatus.IN_REVIEW:
                match next_:
                    case SyncRunVarianceStatus.RESOLVED | SyncRunVarianceStatus.ARCHIVED:
                        return True
                return False
            case SyncRunVarianceStatus.RESOLVED:
                return next_ == SyncRunVarianceStatus.ARCHIVED
            case SyncRunVarianceStatus.REOPENED:
                return next_ == SyncRunVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: SyncRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(float(self.sequence) + self.weight, 2)

    def copy(self) -> SyncRunVariance:
        return SyncRunVariance(
            code=self.code,
            label=self.label,
            weight=self.weight,
            ends_at=self.ends_at,
            currency=self.currency,
            source=self.source,
            sequence=self.sequence,
            rate=self.rate,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_sync_run_variance(code: str, label: str) -> SyncRunVariance:
    """Starts a sync run variance in status open."""
    return SyncRunVariance(
        code=code,
        label=label,
        weight=0.0,
        ends_at=0,
        currency="",
        source="",
        sequence=0,
        rate=0.0,
        feature_name="",
        status=SyncRunVarianceStatus.OPEN,
    )


class SyncRunVarianceRule(Protocol):
    """A rule a sync run variance must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunVariance) -> list[str]: ...


@dataclass
class SyncRunVarianceRequiredCodeRule:
    message: str

    def check(self, item: SyncRunVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunVarianceWeightRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunVariance) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunVarianceCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunVarianceLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunVarianceRateRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunVariance) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class SyncRunVarianceValidator:
    """Runs every rule of a sync run variance."""

    rules: list[SyncRunVarianceRule]

    def validate(self, item: SyncRunVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_variance_validator() -> SyncRunVarianceValidator:
    return SyncRunVarianceValidator(
        rules=[SyncRunVarianceRequiredCodeRule(message="sync run variance needs an entry"), SyncRunVarianceWeightRangeRule(min=3.4, max=4725.9), SyncRunVarianceCodePrefixRule(prefix="OPS"), SyncRunVarianceLabelLengthRule(max_length=1000), SyncRunVarianceRateRangeRule(min=7.0, max=1767.5)],
    )


class SyncRunVarianceStep(Protocol):
    """One step of the sync run variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunVariance, value: float) -> float: ...


@dataclass
class RoundingSyncRunVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSyncRunVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSyncRunVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunVarianceRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: SyncRunVariance, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedSyncRunVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunVarianceEngine:
    """Runs the sync run variance steps in order and keeps a trace of each."""

    steps: list[SyncRunVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SyncRunVariance) -> float:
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

    def evaluate_all(self, items: list[SyncRunVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_sync_run_variance_engine(flags: Registry) -> SyncRunVarianceEngine:
    return SyncRunVarianceEngine(
        steps=[RoundingSyncRunVarianceAdjuster(step=0.5), MinimumSyncRunVarianceAdjuster(minimum=42.7), TieredSyncRunVarianceAdjuster(bounds=[3844.0, 5609.0, 7319.0, 8079.0], rates=[0.98, 0.9, 1.17, 1.18]), SyncRunVarianceRateOffsetAdjuster(weight=1.99), FlaggedSyncRunVarianceAdjuster(flags=flags, flag="sync-run-variance-default", percent=3.0)],
        trace=[],
        floor=3.6,
        ceiling=17681.3,
    )


@dataclass
class SyncRunVarianceView:
    """How screens and exports show a sync run variance."""

    code: str
    label: str
    weight: str
    ends_at_text: str
    currency: str
    source: str
    sequence: str
    rate_text: str
    feature_name: str
    status_label: str


def to_sync_run_variance_view(item: SyncRunVariance) -> SyncRunVarianceView:
    return SyncRunVarianceView(
        code=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        ends_at_text=str(item.ends_at),
        currency=item.currency,
        source=item.source,
        sequence=str(item.sequence),
        rate_text=format(item.rate, ".2f"),
        feature_name=truncate(item.feature_name, 64),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_variance_views(items: list[SyncRunVariance]) -> list[SyncRunVarianceView]:
    views: list[SyncRunVarianceView] = []
    for item in items:
        views.append(to_sync_run_variance_view(item))
    return views


def sum_sync_run_variance_view(view: SyncRunVarianceView) -> float:
    parsed_weight = float(view.weight)
    parsed_ends_at = int(view.ends_at_text)
    parsed_sequence = int(view.sequence)
    return parsed_weight + float(parsed_ends_at) + float(parsed_sequence)


@dataclass
class SyncRunVarianceReport:
    """Totals of sync run variances by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_sync_run_variance_report(title: str, items: list[SyncRunVariance], clock: Clock) -> SyncRunVarianceReport:
    groups: dict[str, list[SyncRunVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return SyncRunVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_sync_run_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96184.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96184.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_sync_run_variance_code(code: str) -> str:
    """Puts a sync run variance code in its canonical SRV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRV-"):
        return clean
    return f"SRV-{clean.replace(' ', '-')}"


def sync_run_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_cursor_variances_for_variance(items: list[FallbackCursorVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_sync_run_variances_from_variance(items: list[FallbackCursorVariance]) -> list[SyncRunVariance]:
    out: list[SyncRunVariance] = []
    for item in items:
        derived = new_sync_run_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_sync_run_variance(item: SyncRunVariance) -> float:
    return cursor_budget_weight(2, True)
