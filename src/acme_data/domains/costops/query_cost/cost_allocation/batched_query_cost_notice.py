"""Batched query cost notices: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.targets.legacy_idle_cluster_summary import LegacyIdleClusterSummary
from acme_data.domains.costops.idle_cluster.targets.regional_idle_cluster_estimate import (
    regional_idle_cluster_estimate_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedQueryCostNoticeStatus(StrEnum):
    """Where a batched query cost notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedQueryCostNotice:
    """The record of a batched query cost notice and its current status."""

    code: str
    title: str
    created_at: int
    batch_size: int
    partition: str
    notes: str
    schema_version: int
    floor_value: float
    status: BatchedQueryCostNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQueryCostNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedQueryCostNoticeStatus) -> bool:
        match self.status:
            case BatchedQueryCostNoticeStatus.REQUESTED:
                match next_:
                    case BatchedQueryCostNoticeStatus.REVOKED | BatchedQueryCostNoticeStatus.EXPIRED:
                        return True
                return False
            case BatchedQueryCostNoticeStatus.GRANTED:
                match next_:
                    case BatchedQueryCostNoticeStatus.REVOKED | BatchedQueryCostNoticeStatus.EXPIRED:
                        return True
                return False
            case BatchedQueryCostNoticeStatus.REVOKED:
                return next_ == BatchedQueryCostNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedQueryCostNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched query cost notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.batch_size) - self.floor_value, 2)

    def copy(self) -> BatchedQueryCostNotice:
        return BatchedQueryCostNotice(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            batch_size=self.batch_size,
            partition=self.partition,
            notes=self.notes,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_query_cost_notice(code: str, title: str) -> BatchedQueryCostNotice:
    """Starts a batched query cost notice in status requested."""
    return BatchedQueryCostNotice(
        code=code,
        title=title,
        created_at=0,
        batch_size=0,
        partition="",
        notes="",
        schema_version=0,
        floor_value=0.0,
        status=BatchedQueryCostNoticeStatus.REQUESTED,
    )


class BatchedQueryCostNoticeRule(Protocol):
    """A rule a batched query cost notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQueryCostNotice) -> list[str]: ...


@dataclass
class BatchedQueryCostNoticeFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BatchedQueryCostNotice) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedQueryCostNoticeNotesLengthRule:
    max_length: int

    def check(self, item: BatchedQueryCostNotice) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQueryCostNoticeCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedQueryCostNotice) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class BatchedQueryCostNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedQueryCostNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class BatchedQueryCostNoticeValidator:
    """Runs every rule of a batched query cost notice."""

    rules: list[BatchedQueryCostNoticeRule]

    def validate(self, item: BatchedQueryCostNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedQueryCostNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQueryCostNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_query_cost_notice_validator() -> BatchedQueryCostNoticeValidator:
    return BatchedQueryCostNoticeValidator(
        rules=[BatchedQueryCostNoticeFloorValueRangeRule(min=9.1, max=1868.3), BatchedQueryCostNoticeNotesLengthRule(max_length=120), BatchedQueryCostNoticeCreatedAtRangeRule(min=1000, max=3600), BatchedQueryCostNoticeAllowedCodeRule(allowed=["seasonal", "global", "tiered"])],
    )


class BatchedQueryCostNoticeStep(Protocol):
    """One step of the batched query cost notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQueryCostNotice, value: float) -> float: ...


@dataclass
class FlaggedBatchedQueryCostNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQueryCostNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedQueryCostNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQueryCostNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleBatchedQueryCostNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedQueryCostNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedQueryCostNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQueryCostNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedQueryCostNoticeEngine:
    """Runs the batched query cost notice steps in order and keeps a trace of each."""

    steps: list[BatchedQueryCostNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedQueryCostNotice) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[BatchedQueryCostNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_query_cost_notice_engine(flags: Registry) -> BatchedQueryCostNoticeEngine:
    return BatchedQueryCostNoticeEngine(
        steps=[FlaggedBatchedQueryCostNoticeAdjuster(flags=flags, flag="batched-query-cost-notice-strict", percent=-9.5), CapBatchedQueryCostNoticeAdjuster(cap=19030.0), TitleBatchedQueryCostNoticeAdjuster(factors={"east": 0.81, "south": 1.04, "west": 1.24}), TieredBatchedQueryCostNoticeAdjuster(bounds=[2150.0, 4347.0, 7206.0, 9534.0], rates=[0.81, 1.08, 0.87, 1.19])],
        trace=[],
        floor=4.1,
        ceiling=26273.8,
    )


@dataclass
class BatchedQueryCostNoticeView:
    """How screens and exports show a batched query cost notice."""

    code: str
    title_text: str
    created_at_text: str
    batch_size: str
    partition_text: str
    notes_text: str
    schema_version_text: str
    floor_value_text: str
    status_label: str


def to_batched_query_cost_notice_view(item: BatchedQueryCostNotice) -> BatchedQueryCostNoticeView:
    return BatchedQueryCostNoticeView(
        code=item.code,
        title_text=item.title,
        created_at_text=str(item.created_at),
        batch_size=str(item.batch_size),
        partition_text=item.partition,
        notes_text=item.notes,
        schema_version_text=str(item.schema_version),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_query_cost_notice_views(items: list[BatchedQueryCostNotice]) -> list[BatchedQueryCostNoticeView]:
    views: list[BatchedQueryCostNoticeView] = []
    for item in items:
        views.append(to_batched_query_cost_notice_view(item))
    return views


def sum_batched_query_cost_notice_view(view: BatchedQueryCostNoticeView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_batch_size = int(view.batch_size)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_created_at) + float(parsed_batch_size) + float(parsed_schema_version)


@dataclass
class BatchedQueryCostNoticeReport:
    """Totals of batched query cost notices by title."""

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


def build_batched_query_cost_notice_report(
    title: str,
    items: list[BatchedQueryCostNotice],
    clock: Clock,
) -> BatchedQueryCostNoticeReport:
    groups: dict[str, list[BatchedQueryCostNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedQueryCostNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return BatchedQueryCostNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_query_cost_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-query-cost-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_query_cost_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84333.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84333.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_idle_cluster_summaries_for_notice(items: list[LegacyIdleClusterSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_query_cost_notices_from_summary(
    items: list[LegacyIdleClusterSummary],
) -> list[BatchedQueryCostNotice]:
    out: list[BatchedQueryCostNotice] = []
    for item in items:
        derived = new_batched_query_cost_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_batched_query_cost_notice(item: BatchedQueryCostNotice) -> str:
    return regional_idle_cluster_estimate_bucket(item.adjusted_value())
