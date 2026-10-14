"""Global idle cluster checkpoints: the record, its validation rules, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_agreement.capped_idle_cluster_agreement import (
    CappedIdleClusterAgreement,
)
from acme_data.domains.costops.idle_cluster.cluster_agreement.scheduled_idle_cluster_milestone import (
    scheduled_idle_cluster_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalIdleClusterCheckpointStatus(StrEnum):
    """Where a global idle cluster checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalIdleClusterCheckpoint:
    """A global idle cluster checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    visible: bool
    created_at: int
    freshness_hours: int
    reviewer: str
    model_id: str
    quantity: int
    status: GlobalIdleClusterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalIdleClusterCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalIdleClusterCheckpointStatus) -> bool:
        match self.status:
            case GlobalIdleClusterCheckpointStatus.REQUESTED:
                match next_:
                    case GlobalIdleClusterCheckpointStatus.REVOKED:
                        return True
                return False
            case GlobalIdleClusterCheckpointStatus.GRANTED:
                match next_:
                    case GlobalIdleClusterCheckpointStatus.REVOKED | GlobalIdleClusterCheckpointStatus.EXPIRED:
                        return True
                return False
            case GlobalIdleClusterCheckpointStatus.REVOKED:
                return next_ == GlobalIdleClusterCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalIdleClusterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global idle cluster checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global idle cluster checkpoint'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.created_at) * float(self.quantity), 2)

    def copy(self) -> GlobalIdleClusterCheckpoint:
        return GlobalIdleClusterCheckpoint(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            visible=self.visible,
            created_at=self.created_at,
            freshness_hours=self.freshness_hours,
            reviewer=self.reviewer,
            model_id=self.model_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_idle_cluster_checkpoint(code: str, title: str) -> GlobalIdleClusterCheckpoint:
    """Starts a global idle cluster checkpoint in status requested."""
    return GlobalIdleClusterCheckpoint(
        code=code,
        title=title,
        timezone="",
        visible=False,
        created_at=0,
        freshness_hours=0,
        reviewer="",
        model_id="",
        quantity=0,
        status=GlobalIdleClusterCheckpointStatus.REQUESTED,
    )


class GlobalIdleClusterCheckpointRule(Protocol):
    """A rule a global idle cluster checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlobalIdleClusterCheckpoint) -> list[str]: ...


@dataclass
class GlobalIdleClusterCheckpointFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalIdleClusterCheckpoint) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalIdleClusterCheckpointRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalIdleClusterCheckpoint) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalIdleClusterCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: GlobalIdleClusterCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalIdleClusterCheckpointAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: GlobalIdleClusterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is out of range"]
        return []


@dataclass
class GlobalIdleClusterCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalIdleClusterCheckpoint) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalIdleClusterCheckpointValidator:
    """Runs every rule of a global idle cluster checkpoint."""

    rules: list[GlobalIdleClusterCheckpointRule]

    def validate(self, item: GlobalIdleClusterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalIdleClusterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalIdleClusterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_idle_cluster_checkpoint_validator() -> GlobalIdleClusterCheckpointValidator:
    return GlobalIdleClusterCheckpointValidator(
        rules=[GlobalIdleClusterCheckpointFreshnessHoursRangeRule(min=80, max=3600), GlobalIdleClusterCheckpointRequiredTimezoneRule(message="global idle cluster checkpoint needs a value"), GlobalIdleClusterCheckpointTitleLengthRule(max_length=255), GlobalIdleClusterCheckpointAllowedTimezoneRule(allowed=["scheduled", "capped"]), GlobalIdleClusterCheckpointQuantityRangeRule(min=86400, max=86400)],
    )


class GlobalIdleClusterCheckpointStep(Protocol):
    """One step of the global idle cluster checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalIdleClusterCheckpoint, value: float) -> float: ...


@dataclass
class TitleGlobalIdleClusterCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalIdleClusterCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalIdleClusterCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalIdleClusterCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalIdleClusterCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalIdleClusterCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalIdleClusterCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalIdleClusterCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalIdleClusterCheckpointEngine:
    """Runs the global idle cluster checkpoint steps in order and keeps a trace of each."""

    steps: list[GlobalIdleClusterCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalIdleClusterCheckpoint) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalIdleClusterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_idle_cluster_checkpoint_engine() -> GlobalIdleClusterCheckpointEngine:
    return GlobalIdleClusterCheckpointEngine(
        steps=[TitleGlobalIdleClusterCheckpointAdjuster(factors={"west": 1.16}), PercentGlobalIdleClusterCheckpointAdjuster(percent=1.4), CapGlobalIdleClusterCheckpointAdjuster(cap=44486.0), RoundingGlobalIdleClusterCheckpointAdjuster(step=0.05)],
        trace=[],
        floor=2.6,
        ceiling=21092.1,
    )


@dataclass
class GlobalIdleClusterCheckpointView:
    """How screens and exports show a global idle cluster checkpoint."""

    code: str
    title_text: str
    timezone: str
    visible: str
    created_at_text: str
    freshness_hours: str
    reviewer: str
    model_id_text: str
    quantity_text: str
    status_label: str


def to_global_idle_cluster_checkpoint_view(item: GlobalIdleClusterCheckpoint) -> GlobalIdleClusterCheckpointView:
    return GlobalIdleClusterCheckpointView(
        code=item.code,
        title_text=item.title,
        timezone=item.timezone,
        visible=f"{item.visible}",
        created_at_text=str(item.created_at),
        freshness_hours=str(item.freshness_hours),
        reviewer=truncate(item.reviewer, 80),
        model_id_text=item.model_id,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_global_idle_cluster_checkpoint_views(
    items: list[GlobalIdleClusterCheckpoint],
) -> list[GlobalIdleClusterCheckpointView]:
    views: list[GlobalIdleClusterCheckpointView] = []
    for item in items:
        views.append(to_global_idle_cluster_checkpoint_view(item))
    return views


def sum_global_idle_cluster_checkpoint_view(view: GlobalIdleClusterCheckpointView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_created_at) + float(parsed_freshness_hours) + float(parsed_quantity)


@dataclass
class GlobalIdleClusterCheckpointReport:
    """Totals of global idle cluster checkpoints by title."""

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


def build_global_idle_cluster_checkpoint_report(
    title: str,
    items: list[GlobalIdleClusterCheckpoint],
    clock: Clock,
) -> GlobalIdleClusterCheckpointReport:
    groups: dict[str, list[GlobalIdleClusterCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalIdleClusterCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalIdleClusterCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_idle_cluster_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def global_idle_cluster_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_capped_idle_cluster_agreements_for_checkpoint(
    items: list[CappedIdleClusterAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_idle_cluster_checkpoints_from_agreement(
    items: list[CappedIdleClusterAgreement],
) -> list[GlobalIdleClusterCheckpoint]:
    out: list[GlobalIdleClusterCheckpoint] = []
    for item in items:
        derived = new_global_idle_cluster_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_global_idle_cluster_checkpoint(item: GlobalIdleClusterCheckpoint) -> str:
    return scheduled_idle_cluster_milestone_bucket(item.weighted_value())
