"""Experiment digests: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.override_item.capped_metric_override import (
    CappedMetricOverride,
    normalize_capped_metric_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentDigestStatus(StrEnum):
    """Where a experiment digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentDigest:
    """A experiment digest as the experiment team keeps it."""

    code: str
    name: str
    created_at: int
    dataset_id: str
    freshness_hours: int
    country: str
    contact_email: str
    partition: str
    cost: float
    status: ExperimentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentDigestStatus) -> bool:
        match self.status:
            case ExperimentDigestStatus.PLANNED:
                return next_ == ExperimentDigestStatus.SCHEDULED or next_ == ExperimentDigestStatus.CANCELLED
            case ExperimentDigestStatus.SCHEDULED:
                return next_ == ExperimentDigestStatus.COMPLETED
            case ExperimentDigestStatus.IN_PROGRESS:
                match next_:
                    case ExperimentDigestStatus.COMPLETED | ExperimentDigestStatus.CANCELLED:
                        return True
                return False
            case ExperimentDigestStatus.COMPLETED:
                return next_ == ExperimentDigestStatus.CANCELLED
        return False

    def move_to(self, next_: ExperimentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'experiment digest'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.cost + float(self.created_at), 2)

    def copy(self) -> ExperimentDigest:
        return ExperimentDigest(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            dataset_id=self.dataset_id,
            freshness_hours=self.freshness_hours,
            country=self.country,
            contact_email=self.contact_email,
            partition=self.partition,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_experiment_digest(code: str, name: str) -> ExperimentDigest:
    """Starts a experiment digest in status planned."""
    return ExperimentDigest(
        code=code,
        name=name,
        created_at=0,
        dataset_id="",
        freshness_hours=0,
        country="",
        contact_email="",
        partition="",
        cost=0.0,
        status=ExperimentDigestStatus.PLANNED,
    )


class ExperimentDigestRule(Protocol):
    """A rule a experiment digest must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentDigest) -> list[str]: ...


@dataclass
class ExperimentDigestDatasetIdLengthRule:
    max_length: int

    def check(self, item: ExperimentDigest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentDigestCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentDigestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentDigest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ExperimentDigestCostRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentDigest) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentDigestRequiredNameRule:
    message: str

    def check(self, item: ExperimentDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentDigestValidator:
    """Runs every rule of a experiment digest."""

    rules: list[ExperimentDigestRule]

    def validate(self, item: ExperimentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_digest_validator() -> ExperimentDigestValidator:
    return ExperimentDigestValidator(
        rules=[ExperimentDigestDatasetIdLengthRule(max_length=1000), ExperimentDigestCodeLengthRule(max_length=16), ExperimentDigestCreatedAtRangeRule(min=32, max=120), ExperimentDigestCostRangeRule(min=9.4, max=719.4), ExperimentDigestRequiredNameRule(message="experiment digest needs a value")],
    )


@dataclass
class ExperimentDigestView:
    """How screens and exports show a experiment digest."""

    code: str
    name: str
    created_at: str
    dataset_id: str
    freshness_hours: str
    country: str
    contact_email: str
    partition: str
    cost: str
    status_label: str


def to_experiment_digest_view(item: ExperimentDigest) -> ExperimentDigestView:
    return ExperimentDigestView(
        code=item.code,
        name=item.name,
        created_at=str(item.created_at),
        dataset_id=item.dataset_id,
        freshness_hours=str(item.freshness_hours),
        country=item.country,
        contact_email=item.contact_email,
        partition=item.partition,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_digest_views(items: list[ExperimentDigest]) -> list[ExperimentDigestView]:
    views: list[ExperimentDigestView] = []
    for item in items:
        views.append(to_experiment_digest_view(item))
    return views


def sum_experiment_digest_view(view: ExperimentDigestView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_cost = float(view.cost)
    return float(parsed_created_at) + float(parsed_freshness_hours) + parsed_cost


@dataclass
class ExperimentDigestReport:
    """Totals of experiment digests by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_experiment_digest_report(
    title: str,
    items: list[ExperimentDigest],
    clock: Clock,
) -> ExperimentDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_experiment_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_experiment_digest(score: float) -> str:
    """Names the band a experiment digest score falls in."""
    if score < 27.8:
        return "low"
    if score < 30.6:
        return "ok"
    return "medium"


def normalize_experiment_digest_code(code: str) -> str:
    """Puts a experiment digest code in its canonical ED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ED-"):
        return clean
    return f"ED-{clean.replace(' ', '-')}"


def summarize_capped_metric_overrides_for_digest(items: list[CappedMetricOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_experiment_digests_from_override(items: list[CappedMetricOverride]) -> list[ExperimentDigest]:
    out: list[ExperimentDigest] = []
    for item in items:
        derived = new_experiment_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_experiment_digest(item: ExperimentDigest) -> str:
    return normalize_capped_metric_override_code(item.code)
