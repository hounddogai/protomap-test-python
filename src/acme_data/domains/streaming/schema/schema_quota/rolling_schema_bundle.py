"""Rolling schema bundles: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.exception.seasonal_consumer_lag_metric import (
    normalize_seasonal_consumer_lag_metric_code,
)
from acme_data.domains.streaming.consumer_lag.exception.weighted_consumer_lag_batch import WeightedConsumerLagBatch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingSchemaBundleStatus(StrEnum):
    """Where a rolling schema bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingSchemaBundle:
    """One rolling schema bundle, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    title: str
    starts_at: int
    expires_at: int
    updated_at: int
    cost: float
    rate: float
    phone: str
    status: RollingSchemaBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSchemaBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingSchemaBundleStatus) -> bool:
        match self.status:
            case RollingSchemaBundleStatus.PLANNED:
                match next_:
                    case RollingSchemaBundleStatus.COMPLETED:
                        return True
                return False
            case RollingSchemaBundleStatus.SCHEDULED:
                match next_:
                    case RollingSchemaBundleStatus.IN_PROGRESS:
                        return True
                return False
            case RollingSchemaBundleStatus.IN_PROGRESS:
                return next_ == RollingSchemaBundleStatus.CANCELLED
            case RollingSchemaBundleStatus.COMPLETED:
                return next_ == RollingSchemaBundleStatus.CANCELLED
        return False

    def move_to(self, next_: RollingSchemaBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling schema bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(float(self.starts_at) - self.ceiling, 2)

    def copy(self) -> RollingSchemaBundle:
        return RollingSchemaBundle(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            title=self.title,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            updated_at=self.updated_at,
            cost=self.cost,
            rate=self.rate,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_schema_bundle(code: str, name: str) -> RollingSchemaBundle:
    """Starts a rolling schema bundle in status planned."""
    return RollingSchemaBundle(
        code=code,
        name=name,
        ceiling=0.0,
        title="",
        starts_at=0,
        expires_at=0,
        updated_at=0,
        cost=0.0,
        rate=0.0,
        phone="",
        status=RollingSchemaBundleStatus.PLANNED,
    )


class RollingSchemaBundleRule(Protocol):
    """A rule a rolling schema bundle must pass. Check returns its problems, or none."""

    def check(self, item: RollingSchemaBundle) -> list[str]: ...


@dataclass
class RollingSchemaBundleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RollingSchemaBundle) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSchemaBundleTitleLengthRule:
    max_length: int

    def check(self, item: RollingSchemaBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSchemaBundleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingSchemaBundle) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RollingSchemaBundleRequiredPhoneRule:
    message: str

    def check(self, item: RollingSchemaBundle) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSchemaBundlePhoneLengthRule:
    max_length: int

    def check(self, item: RollingSchemaBundle) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSchemaBundleValidator:
    """Runs every rule of a rolling schema bundle."""

    rules: list[RollingSchemaBundleRule]

    def validate(self, item: RollingSchemaBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSchemaBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSchemaBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_schema_bundle_validator() -> RollingSchemaBundleValidator:
    return RollingSchemaBundleValidator(
        rules=[RollingSchemaBundleCeilingRangeRule(min=6.5, max=4047.1), RollingSchemaBundleTitleLengthRule(max_length=64), RollingSchemaBundleUpdatedAtRangeRule(min=16, max=255), RollingSchemaBundleRequiredPhoneRule(message="rolling schema bundle needs this field"), RollingSchemaBundlePhoneLengthRule(max_length=255)],
    )


@dataclass
class RollingSchemaBundleView:
    """How screens and exports show a rolling schema bundle."""

    code: str
    name: str
    ceiling: str
    title: str
    starts_at_text: str
    expires_at: str
    updated_at: str
    cost: str
    rate: str
    phone_text: str
    status_label: str


def to_rolling_schema_bundle_view(item: RollingSchemaBundle) -> RollingSchemaBundleView:
    return RollingSchemaBundleView(
        code=item.code,
        name=truncate(item.name, 120),
        ceiling=format(item.ceiling, ".2f"),
        title=truncate(item.title, 64),
        starts_at_text=str(item.starts_at),
        expires_at=str(item.expires_at),
        updated_at=str(item.updated_at),
        cost=format(item.cost, ".2f"),
        rate=format(item.rate, ".2f"),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_schema_bundle_views(items: list[RollingSchemaBundle]) -> list[RollingSchemaBundleView]:
    views: list[RollingSchemaBundleView] = []
    for item in items:
        views.append(to_rolling_schema_bundle_view(item))
    return views


def sum_rolling_schema_bundle_view(view: RollingSchemaBundleView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_ceiling + float(parsed_starts_at) + float(parsed_expires_at)


@dataclass
class RollingSchemaBundleReport:
    """Totals of rolling schema bundles by name."""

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


def build_rolling_schema_bundle_report(
    title: str,
    items: list[RollingSchemaBundle],
    clock: Clock,
) -> RollingSchemaBundleReport:
    groups: dict[str, list[RollingSchemaBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingSchemaBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RollingSchemaBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_schema_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84155.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84155.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_schema_bundle_code(code: str) -> str:
    """Puts a rolling schema bundle code in its canonical RSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSB-"):
        return clean
    return f"RSB-{clean.replace(' ', '-')}"


def summarize_weighted_consumer_lag_batches_for_bundle(items: list[WeightedConsumerLagBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_schema_bundles_from_batch(items: list[WeightedConsumerLagBatch]) -> list[RollingSchemaBundle]:
    out: list[RollingSchemaBundle] = []
    for item in items:
        derived = new_rolling_schema_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_rolling_schema_bundle(item: RollingSchemaBundle) -> str:
    return normalize_seasonal_consumer_lag_metric_code(item.code)
