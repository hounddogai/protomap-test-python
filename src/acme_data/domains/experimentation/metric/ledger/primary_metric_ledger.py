"""Primary metric ledgers: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.entry.scheduled_variant_entry import scheduled_variant_entry_bucket
from acme_data.domains.experimentation.variant.entry.variant_notice import VariantNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryMetricLedgerStatus(StrEnum):
    """Where a primary metric ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryMetricLedger:
    """The record of a primary metric ledger and its current status."""

    code: str
    title: str
    reviewer: str
    drift: float
    pinned: bool
    name: str
    limit: int
    status: PrimaryMetricLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMetricLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMetricLedgerStatus) -> bool:
        match self.status:
            case PrimaryMetricLedgerStatus.PLANNED:
                return next_ == PrimaryMetricLedgerStatus.COMPLETED
            case PrimaryMetricLedgerStatus.SCHEDULED:
                return next_ == PrimaryMetricLedgerStatus.COMPLETED or next_ == PrimaryMetricLedgerStatus.CANCELLED
            case PrimaryMetricLedgerStatus.IN_PROGRESS:
                return next_ == PrimaryMetricLedgerStatus.COMPLETED or next_ == PrimaryMetricLedgerStatus.CANCELLED
            case PrimaryMetricLedgerStatus.COMPLETED:
                match next_:
                    case PrimaryMetricLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMetricLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary metric ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.limit) - self.drift, 2)

    def copy(self) -> PrimaryMetricLedger:
        return PrimaryMetricLedger(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            drift=self.drift,
            pinned=self.pinned,
            name=self.name,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_metric_ledger(code: str, title: str) -> PrimaryMetricLedger:
    """Starts a primary metric ledger in status planned."""
    return PrimaryMetricLedger(
        code=code,
        title=title,
        reviewer="",
        drift=0.0,
        pinned=False,
        name="",
        limit=0,
        status=PrimaryMetricLedgerStatus.PLANNED,
    )


class PrimaryMetricLedgerRule(Protocol):
    """A rule a primary metric ledger must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMetricLedger) -> list[str]: ...


@dataclass
class PrimaryMetricLedgerTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryMetricLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryMetricLedgerLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMetricLedger) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMetricLedgerRequiredCodeRule:
    message: str

    def check(self, item: PrimaryMetricLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMetricLedgerRequiredNameRule:
    message: str

    def check(self, item: PrimaryMetricLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMetricLedgerDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryMetricLedger) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMetricLedgerValidator:
    """Runs every rule of a primary metric ledger."""

    rules: list[PrimaryMetricLedgerRule]

    def validate(self, item: PrimaryMetricLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryMetricLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMetricLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_metric_ledger_validator() -> PrimaryMetricLedgerValidator:
    return PrimaryMetricLedgerValidator(
        rules=[PrimaryMetricLedgerTitleLengthRule(max_length=16), PrimaryMetricLedgerLimitRangeRule(min=80, max=80), PrimaryMetricLedgerRequiredCodeRule(message="primary metric ledger needs a value"), PrimaryMetricLedgerRequiredNameRule(message="primary metric ledger needs an entry"), PrimaryMetricLedgerDriftRangeRule(min=5.4, max=1917.4)],
    )


@dataclass
class PrimaryMetricLedgerView:
    """How screens and exports show a primary metric ledger."""

    code: str
    title: str
    reviewer: str
    drift: str
    pinned: str
    name: str
    limit_text: str
    status_label: str


def to_primary_metric_ledger_view(item: PrimaryMetricLedger) -> PrimaryMetricLedgerView:
    return PrimaryMetricLedgerView(
        code=truncate(item.code, 120),
        title=item.title,
        reviewer=item.reviewer,
        drift=format(item.drift, ".2f"),
        pinned=f"{item.pinned}",
        name=item.name,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_primary_metric_ledger_views(items: list[PrimaryMetricLedger]) -> list[PrimaryMetricLedgerView]:
    views: list[PrimaryMetricLedgerView] = []
    for item in items:
        views.append(to_primary_metric_ledger_view(item))
    return views


def sum_primary_metric_ledger_view(view: PrimaryMetricLedgerView) -> float:
    parsed_drift = float(view.drift)
    parsed_limit = int(view.limit_text)
    return parsed_drift + float(parsed_limit)


@dataclass
class PrimaryMetricLedgerReport:
    """Totals of primary metric ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_metric_ledger_report(
    title: str,
    items: list[PrimaryMetricLedger],
    clock: Clock,
) -> PrimaryMetricLedgerReport:
    groups: dict[str, list[PrimaryMetricLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryMetricLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PrimaryMetricLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_metric_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_primary_metric_ledger_code(code: str) -> str:
    """Puts a primary metric ledger code in its canonical PML- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PML-"):
        return clean
    return f"PML-{clean.replace(' ', '-')}"


def summarize_variant_notices_for_ledger(items: list[VariantNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_primary_metric_ledgers_from_notice(items: list[VariantNotice]) -> list[PrimaryMetricLedger]:
    out: list[PrimaryMetricLedger] = []
    for item in items:
        derived = new_primary_metric_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_primary_metric_ledger(item: PrimaryMetricLedger) -> str:
    return scheduled_variant_entry_bucket(item.adjusted_load())
