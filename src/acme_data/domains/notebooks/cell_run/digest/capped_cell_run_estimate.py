"""Capped cell run estimates: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.budget.manual_snapshot_proposal import manual_snapshot_proposal_weight
from acme_data.domains.notebooks.snapshot.budget.seasonal_snapshot_budget import SeasonalSnapshotBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCellRunEstimateStatus(StrEnum):
    """Where a capped cell run estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedCellRunEstimate:
    """A capped cell run estimate as the cell run team keeps it."""

    code: str
    name: str
    schema_version: int
    active: bool
    retries: int
    reviewer: str
    segment: str
    owner_id: str
    attempts: int
    version: int
    status: CappedCellRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunEstimateStatus) -> bool:
        match self.status:
            case CappedCellRunEstimateStatus.IDLE:
                match next_:
                    case CappedCellRunEstimateStatus.DRAINING:
                        return True
                return False
            case CappedCellRunEstimateStatus.WARMING:
                match next_:
                    case CappedCellRunEstimateStatus.DRAINING:
                        return True
                return False
            case CappedCellRunEstimateStatus.READY:
                return next_ == CappedCellRunEstimateStatus.STOPPED
            case CappedCellRunEstimateStatus.DRAINING:
                return next_ == CappedCellRunEstimateStatus.STOPPED
        return False

    def move_to(self, next_: CappedCellRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.attempts) - float(self.version), 2)

    def copy(self) -> CappedCellRunEstimate:
        return CappedCellRunEstimate(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            active=self.active,
            retries=self.retries,
            reviewer=self.reviewer,
            segment=self.segment,
            owner_id=self.owner_id,
            attempts=self.attempts,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_cell_run_estimate(code: str, name: str) -> CappedCellRunEstimate:
    """Starts a capped cell run estimate in status idle."""
    return CappedCellRunEstimate(
        code=code,
        name=name,
        schema_version=0,
        active=False,
        retries=0,
        reviewer="",
        segment="",
        owner_id="",
        attempts=0,
        version=0,
        status=CappedCellRunEstimateStatus.IDLE,
    )


class CappedCellRunEstimateRule(Protocol):
    """A rule a capped cell run estimate must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunEstimate) -> list[str]: ...


@dataclass
class CappedCellRunEstimateRequiredNameRule:
    message: str

    def check(self, item: CappedCellRunEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunEstimateCodeLengthRule:
    max_length: int

    def check(self, item: CappedCellRunEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunEstimateActiveGuardRule:
    limit: int

    def check(self, item: CappedCellRunEstimate) -> list[str]:
        if item.active and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedCellRunEstimateRequiredReviewerRule:
    message: str

    def check(self, item: CappedCellRunEstimate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunEstimateRequiredCodeRule:
    message: str

    def check(self, item: CappedCellRunEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunEstimateValidator:
    """Runs every rule of a capped cell run estimate."""

    rules: list[CappedCellRunEstimateRule]

    def validate(self, item: CappedCellRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCellRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_estimate_validator() -> CappedCellRunEstimateValidator:
    return CappedCellRunEstimateValidator(
        rules=[CappedCellRunEstimateRequiredNameRule(message="capped cell run estimate needs this field"), CappedCellRunEstimateCodeLengthRule(max_length=86400), CappedCellRunEstimateActiveGuardRule(limit=80), CappedCellRunEstimateRequiredReviewerRule(message="capped cell run estimate needs a value"), CappedCellRunEstimateRequiredCodeRule(message="capped cell run estimate needs an entry")],
    )


@dataclass
class CappedCellRunEstimateReport:
    """Totals of capped cell run estimates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_capped_cell_run_estimate_report(
    title: str,
    items: list[CappedCellRunEstimate],
    clock: Clock,
) -> CappedCellRunEstimateReport:
    groups: dict[str, list[CappedCellRunEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCellRunEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return CappedCellRunEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_cell_run_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_cell_run_estimate(score: float) -> str:
    """Names the band a capped cell run estimate score falls in."""
    if score < 12.1:
        return "high"
    if score < 17.1:
        return "watch"
    return "minimal"


def summarize_seasonal_snapshot_budgets_for_estimate(items: list[SeasonalSnapshotBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_capped_cell_run_estimates_from_budget(
    items: list[SeasonalSnapshotBudget],
) -> list[CappedCellRunEstimate]:
    out: list[CappedCellRunEstimate] = []
    for item in items:
        derived = new_capped_cell_run_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_capped_cell_run_estimate(item: CappedCellRunEstimate) -> float:
    return manual_snapshot_proposal_weight(1, True)
