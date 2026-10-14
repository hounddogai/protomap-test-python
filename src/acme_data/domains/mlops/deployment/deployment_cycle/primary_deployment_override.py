"""Primary deployment overrides: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDeploymentOverrideStatus(StrEnum):
    """Where a primary deployment override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryDeploymentOverride:
    """The record of a primary deployment override and its current status."""

    code: str
    name: str
    null_ratio: float
    capacity: int
    ends_at: int
    status: PrimaryDeploymentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDeploymentOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDeploymentOverrideStatus) -> bool:
        match self.status:
            case PrimaryDeploymentOverrideStatus.DRAFT:
                match next_:
                    case PrimaryDeploymentOverrideStatus.PENDING | PrimaryDeploymentOverrideStatus.CLOSED:
                        return True
                return False
            case PrimaryDeploymentOverrideStatus.PENDING:
                return next_ == PrimaryDeploymentOverrideStatus.SUSPENDED or next_ == PrimaryDeploymentOverrideStatus.CLOSED
            case PrimaryDeploymentOverrideStatus.ACTIVE:
                return next_ == PrimaryDeploymentOverrideStatus.SUSPENDED or next_ == PrimaryDeploymentOverrideStatus.CLOSED
            case PrimaryDeploymentOverrideStatus.SUSPENDED:
                match next_:
                    case PrimaryDeploymentOverrideStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDeploymentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary deployment override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.null_ratio - float(self.capacity), 2)

    def copy(self) -> PrimaryDeploymentOverride:
        return PrimaryDeploymentOverride(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_deployment_override(code: str, name: str) -> PrimaryDeploymentOverride:
    """Starts a primary deployment override in status draft."""
    return PrimaryDeploymentOverride(
        code=code,
        name=name,
        null_ratio=0.0,
        capacity=0,
        ends_at=0,
        status=PrimaryDeploymentOverrideStatus.DRAFT,
    )


class PrimaryDeploymentOverrideAdjuster(Protocol):
    """One step of the primary deployment override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDeploymentOverride, value: float) -> float: ...


@dataclass
class CapPrimaryDeploymentOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDeploymentOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryDeploymentOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryDeploymentOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryDeploymentOverrideNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: PrimaryDeploymentOverride, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class PrimaryDeploymentOverrideEngine:
    """Runs the primary deployment override steps in order and keeps a trace of each."""

    steps: list[PrimaryDeploymentOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryDeploymentOverride) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PrimaryDeploymentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_deployment_override_engine() -> PrimaryDeploymentOverrideEngine:
    return PrimaryDeploymentOverrideEngine(
        steps=[CapPrimaryDeploymentOverrideAdjuster(cap=4936.0), RoundingPrimaryDeploymentOverrideAdjuster(step=5.0), PrimaryDeploymentOverrideNullRatioOffsetAdjuster(weight=0.13)],
        trace=[],
        floor=0.9,
        ceiling=74495.9,
    )


@dataclass
class PrimaryDeploymentOverrideView:
    """How screens and exports show a primary deployment override."""

    code_text: str
    name_text: str
    null_ratio_text: str
    capacity: str
    ends_at: str
    status_label: str


def to_primary_deployment_override_view(item: PrimaryDeploymentOverride) -> PrimaryDeploymentOverrideView:
    return PrimaryDeploymentOverrideView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        capacity=str(item.capacity),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_deployment_override_views(
    items: list[PrimaryDeploymentOverride],
) -> list[PrimaryDeploymentOverrideView]:
    views: list[PrimaryDeploymentOverrideView] = []
    for item in items:
        views.append(to_primary_deployment_override_view(item))
    return views


def sum_primary_deployment_override_view(view: PrimaryDeploymentOverrideView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_capacity = int(view.capacity)
    parsed_ends_at = int(view.ends_at)
    return parsed_null_ratio + float(parsed_capacity) + float(parsed_ends_at)


@dataclass
class PrimaryDeploymentOverrideReport:
    """Totals of primary deployment overrides by name."""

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


def build_primary_deployment_override_report(
    title: str,
    items: list[PrimaryDeploymentOverride],
    clock: Clock,
) -> PrimaryDeploymentOverrideReport:
    groups: dict[str, list[PrimaryDeploymentOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDeploymentOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return PrimaryDeploymentOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_deployment_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-deployment-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_deployment_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def primary_deployment_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56529.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56529.0:
            break
        spent += amount
        accepted += 1
    return accepted
