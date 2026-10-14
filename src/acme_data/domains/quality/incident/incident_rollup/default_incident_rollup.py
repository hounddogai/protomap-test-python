"""Default incident rollups: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.proposal.check_run_preference import normalize_check_run_preference_code
from acme_data.domains.quality.check_run.proposal.rolling_check_run_proposal import RollingCheckRunProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultIncidentRollupStatus(StrEnum):
    """Where a default incident rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultIncidentRollup:
    """A default incident rollup as the incident team keeps it."""

    code: str
    name: str
    approved: bool
    visible: bool
    row_count: int
    starts_at: int
    priority: int
    discount: float
    grace_days: int
    status: DefaultIncidentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultIncidentRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultIncidentRollupStatus) -> bool:
        match self.status:
            case DefaultIncidentRollupStatus.DRAFT:
                match next_:
                    case DefaultIncidentRollupStatus.ACTIVE | DefaultIncidentRollupStatus.CLOSED:
                        return True
                return False
            case DefaultIncidentRollupStatus.PENDING:
                match next_:
                    case DefaultIncidentRollupStatus.ACTIVE:
                        return True
                return False
            case DefaultIncidentRollupStatus.ACTIVE:
                match next_:
                    case DefaultIncidentRollupStatus.CLOSED:
                        return True
                return False
            case DefaultIncidentRollupStatus.SUSPENDED:
                return next_ == DefaultIncidentRollupStatus.CLOSED
        return False

    def move_to(self, next_: DefaultIncidentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default incident rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'default incident rollup'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.priority) * float(self.row_count), 2)

    def copy(self) -> DefaultIncidentRollup:
        return DefaultIncidentRollup(
            code=self.code,
            name=self.name,
            approved=self.approved,
            visible=self.visible,
            row_count=self.row_count,
            starts_at=self.starts_at,
            priority=self.priority,
            discount=self.discount,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_incident_rollup(code: str, name: str) -> DefaultIncidentRollup:
    """Starts a default incident rollup in status draft."""
    return DefaultIncidentRollup(
        code=code,
        name=name,
        approved=False,
        visible=False,
        row_count=0,
        starts_at=0,
        priority=0,
        discount=0.0,
        grace_days=0,
        status=DefaultIncidentRollupStatus.DRAFT,
    )


class DefaultIncidentRollupStep(Protocol):
    """One step of the default incident rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultIncidentRollup, value: float) -> float: ...


@dataclass
class TieredDefaultIncidentRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultIncidentRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultIncidentRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultIncidentRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultIncidentRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultIncidentRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultIncidentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultIncidentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultIncidentRollupEngine:
    """Runs the default incident rollup steps in order and keeps a trace of each."""

    steps: list[DefaultIncidentRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultIncidentRollup) -> float:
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

    def evaluate_all(self, items: list[DefaultIncidentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_incident_rollup_engine(flags: Registry) -> DefaultIncidentRollupEngine:
    return DefaultIncidentRollupEngine(
        steps=[TieredDefaultIncidentRollupAdjuster(bounds=[8320.0, 8698.0, 8990.0], rates=[1.15, 1.18, 1.2]), CapDefaultIncidentRollupAdjuster(cap=28108.0), RoundingDefaultIncidentRollupAdjuster(step=1.0), FlaggedDefaultIncidentRollupAdjuster(flags=flags, flag="default-incident-rollup-adaptive", percent=-0.2)],
        trace=[],
        floor=2.8,
        ceiling=63513.8,
    )


@dataclass
class DefaultIncidentRollupReport:
    """Totals of default incident rollups by name."""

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


def build_default_incident_rollup_report(
    title: str,
    items: list[DefaultIncidentRollup],
    clock: Clock,
) -> DefaultIncidentRollupReport:
    groups: dict[str, list[DefaultIncidentRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultIncidentRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return DefaultIncidentRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_incident_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_incident_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def default_incident_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11430.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11430.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_incident_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_rolling_check_run_proposals_for_rollup(items: list[RollingCheckRunProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_default_incident_rollups_from_proposal(
    items: list[RollingCheckRunProposal],
) -> list[DefaultIncidentRollup]:
    out: list[DefaultIncidentRollup] = []
    for item in items:
        derived = new_default_incident_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_default_incident_rollup(item: DefaultIncidentRollup) -> str:
    return normalize_check_run_preference_code(item.code)
