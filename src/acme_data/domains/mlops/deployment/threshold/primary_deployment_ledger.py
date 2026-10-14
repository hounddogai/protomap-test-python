"""Primary deployment ledgers: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_budget.regional_training_run_request import (
    classify_regional_training_run_request,
)
from acme_data.domains.mlops.training_run.run_budget.training_run_variance import TrainingRunVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDeploymentLedgerStatus(StrEnum):
    """Where a primary deployment ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryDeploymentLedger:
    """A primary deployment ledger as the deployment team keeps it."""

    code: str
    name: str
    title: str
    job_id: str
    starts_at: int
    status: PrimaryDeploymentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDeploymentLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDeploymentLedgerStatus) -> bool:
        match self.status:
            case PrimaryDeploymentLedgerStatus.NEW:
                return next_ == PrimaryDeploymentLedgerStatus.FAILED
            case PrimaryDeploymentLedgerStatus.QUEUED:
                match next_:
                    case PrimaryDeploymentLedgerStatus.RUNNING | PrimaryDeploymentLedgerStatus.FAILED:
                        return True
                return False
            case PrimaryDeploymentLedgerStatus.RUNNING:
                return next_ == PrimaryDeploymentLedgerStatus.FAILED
            case PrimaryDeploymentLedgerStatus.DONE:
                return next_ == PrimaryDeploymentLedgerStatus.FAILED
        return False

    def move_to(self, next_: PrimaryDeploymentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary deployment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> PrimaryDeploymentLedger:
        return PrimaryDeploymentLedger(
            code=self.code,
            name=self.name,
            title=self.title,
            job_id=self.job_id,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_deployment_ledger(code: str, name: str) -> PrimaryDeploymentLedger:
    """Starts a primary deployment ledger in status new."""
    return PrimaryDeploymentLedger(
        code=code,
        name=name,
        title="",
        job_id="",
        starts_at=0,
        status=PrimaryDeploymentLedgerStatus.NEW,
    )


class PrimaryDeploymentLedgerRule(Protocol):
    """A rule a primary deployment ledger must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDeploymentLedger) -> list[str]: ...


@dataclass
class PrimaryDeploymentLedgerRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDeploymentLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeploymentLedgerTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryDeploymentLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDeploymentLedgerNameLengthRule:
    max_length: int

    def check(self, item: PrimaryDeploymentLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDeploymentLedgerCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDeploymentLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDeploymentLedgerRequiredJobIdRule:
    message: str

    def check(self, item: PrimaryDeploymentLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDeploymentLedgerStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDeploymentLedger) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryDeploymentLedgerValidator:
    """Runs every rule of a primary deployment ledger."""

    rules: list[PrimaryDeploymentLedgerRule]

    def validate(self, item: PrimaryDeploymentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDeploymentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDeploymentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_deployment_ledger_validator() -> PrimaryDeploymentLedgerValidator:
    return PrimaryDeploymentLedgerValidator(
        rules=[PrimaryDeploymentLedgerRequiredCodeRule(message="primary deployment ledger needs an entry"), PrimaryDeploymentLedgerTitleLengthRule(max_length=255), PrimaryDeploymentLedgerNameLengthRule(max_length=86400), PrimaryDeploymentLedgerCodePrefixRule(prefix="REF"), PrimaryDeploymentLedgerRequiredJobIdRule(message="primary deployment ledger needs a value"), PrimaryDeploymentLedgerStartsAtRangeRule(min=64, max=120)],
    )


@dataclass
class PrimaryDeploymentLedgerView:
    """How screens and exports show a primary deployment ledger."""

    code: str
    name_text: str
    title_text: str
    job_id: str
    starts_at: str
    status_label: str


def to_primary_deployment_ledger_view(item: PrimaryDeploymentLedger) -> PrimaryDeploymentLedgerView:
    return PrimaryDeploymentLedgerView(
        code=item.code,
        name_text=item.name,
        title_text=item.title,
        job_id=truncate(item.job_id, 120),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_deployment_ledger_views(items: list[PrimaryDeploymentLedger]) -> list[PrimaryDeploymentLedgerView]:
    views: list[PrimaryDeploymentLedgerView] = []
    for item in items:
        views.append(to_primary_deployment_ledger_view(item))
    return views


def sum_primary_deployment_ledger_view(view: PrimaryDeploymentLedgerView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class PrimaryDeploymentLedgerReport:
    """Totals of primary deployment ledgers by name."""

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


def build_primary_deployment_ledger_report(
    title: str,
    items: list[PrimaryDeploymentLedger],
    clock: Clock,
) -> PrimaryDeploymentLedgerReport:
    groups: dict[str, list[PrimaryDeploymentLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDeploymentLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryDeploymentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_deployment_ledger(score: float) -> str:
    """Names the band a primary deployment ledger score falls in."""
    if score < 29.0:
        return "ok"
    if score < 59.9:
        return "low"
    return "critical"


def merge_primary_deployment_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_deployment_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_training_run_variances_for_ledger(items: list[TrainingRunVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_deployment_ledgers_from_variance(
    items: list[TrainingRunVariance],
) -> list[PrimaryDeploymentLedger]:
    out: list[PrimaryDeploymentLedger] = []
    for item in items:
        derived = new_primary_deployment_ledger(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_primary_deployment_ledger(item: PrimaryDeploymentLedger) -> str:
    return classify_regional_training_run_request(item.measured_value())
