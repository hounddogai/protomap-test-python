"""Tiered chargeback targets: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_rollup import (
    WarehouseCreditRollup,
    classify_warehouse_credit_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredChargebackTargetStatus(StrEnum):
    """Where a tiered chargeback target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredChargebackTarget:
    """The record of a tiered chargeback target and its current status."""

    code: str
    title: str
    region: str
    attempts: int
    approved: bool
    ends_at: int
    status: TieredChargebackTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredChargebackTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredChargebackTargetStatus) -> bool:
        match self.status:
            case TieredChargebackTargetStatus.DRAFT:
                return next_ == TieredChargebackTargetStatus.PENDING or next_ == TieredChargebackTargetStatus.CLOSED
            case TieredChargebackTargetStatus.PENDING:
                return next_ == TieredChargebackTargetStatus.SUSPENDED or next_ == TieredChargebackTargetStatus.CLOSED
            case TieredChargebackTargetStatus.ACTIVE:
                match next_:
                    case TieredChargebackTargetStatus.SUSPENDED | TieredChargebackTargetStatus.CLOSED:
                        return True
                return False
            case TieredChargebackTargetStatus.SUSPENDED:
                match next_:
                    case TieredChargebackTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredChargebackTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered chargeback target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered chargeback target'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) + float(self.attempts), 2)

    def copy(self) -> TieredChargebackTarget:
        return TieredChargebackTarget(
            code=self.code,
            title=self.title,
            region=self.region,
            attempts=self.attempts,
            approved=self.approved,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_chargeback_target(code: str, title: str) -> TieredChargebackTarget:
    """Starts a tiered chargeback target in status draft."""
    return TieredChargebackTarget(
        code=code,
        title=title,
        region="",
        attempts=0,
        approved=False,
        ends_at=0,
        status=TieredChargebackTargetStatus.DRAFT,
    )


class TieredChargebackTargetRule(Protocol):
    """A rule a tiered chargeback target must pass. Check returns its problems, or none."""

    def check(self, item: TieredChargebackTarget) -> list[str]: ...


@dataclass
class TieredChargebackTargetApprovedGuardRule:
    limit: int

    def check(self, item: TieredChargebackTarget) -> list[str]:
        if item.approved and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredChargebackTargetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TieredChargebackTarget) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredChargebackTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredChargebackTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class TieredChargebackTargetRequiredRegionRule:
    message: str

    def check(self, item: TieredChargebackTarget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackTargetRequiredCodeRule:
    message: str

    def check(self, item: TieredChargebackTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackTargetCodePrefixRule:
    prefix: str

    def check(self, item: TieredChargebackTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredChargebackTargetValidator:
    """Runs every rule of a tiered chargeback target."""

    rules: list[TieredChargebackTargetRule]

    def validate(self, item: TieredChargebackTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredChargebackTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredChargebackTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_chargeback_target_validator() -> TieredChargebackTargetValidator:
    return TieredChargebackTargetValidator(
        rules=[TieredChargebackTargetApprovedGuardRule(limit=80), TieredChargebackTargetAttemptsRangeRule(min=1000, max=1000), TieredChargebackTargetAllowedCodeRule(allowed=["lenient", "adaptive", "seasonal"]), TieredChargebackTargetRequiredRegionRule(message="tiered chargeback target needs an entry"), TieredChargebackTargetRequiredCodeRule(message="tiered chargeback target needs a value"), TieredChargebackTargetCodePrefixRule(prefix="X")],
    )


class TieredChargebackTargetAdjuster(Protocol):
    """One step of the tiered chargeback target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredChargebackTarget, value: float) -> float: ...


@dataclass
class FlaggedTieredChargebackTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredChargebackTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredChargebackTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredChargebackTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredChargebackTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredChargebackTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredChargebackTargetEngine:
    """Runs the tiered chargeback target steps in order and keeps a trace of each."""

    steps: list[TieredChargebackTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredChargebackTarget) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredChargebackTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_chargeback_target_engine(flags: Registry) -> TieredChargebackTargetEngine:
    return TieredChargebackTargetEngine(
        steps=[FlaggedTieredChargebackTargetAdjuster(flags=flags, flag="tiered-chargeback-target-primary", percent=7.6), TieredTieredChargebackTargetAdjuster(bounds=[2284.0, 3303.0, 6317.0, 9424.0], rates=[0.96, 0.82, 1.12, 1.15]), CapTieredChargebackTargetAdjuster(cap=21000.0)],
        trace=[],
        floor=4.7,
        ceiling=11053.6,
    )


@dataclass
class TieredChargebackTargetView:
    """How screens and exports show a tiered chargeback target."""

    code: str
    title: str
    region: str
    attempts: str
    approved: str
    ends_at: str
    status_label: str


def to_tiered_chargeback_target_view(item: TieredChargebackTarget) -> TieredChargebackTargetView:
    return TieredChargebackTargetView(
        code=item.code,
        title=item.title,
        region=item.region,
        attempts=str(item.attempts),
        approved=f"{item.approved}",
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_chargeback_target_views(items: list[TieredChargebackTarget]) -> list[TieredChargebackTargetView]:
    views: list[TieredChargebackTargetView] = []
    for item in items:
        views.append(to_tiered_chargeback_target_view(item))
    return views


def sum_tiered_chargeback_target_view(view: TieredChargebackTargetView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_attempts) + float(parsed_ends_at)


@dataclass
class TieredChargebackTargetReport:
    """Totals of tiered chargeback targets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_tiered_chargeback_target_report(
    title: str,
    items: list[TieredChargebackTarget],
    clock: Clock,
) -> TieredChargebackTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredChargebackTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_chargeback_target(score: float) -> str:
    """Names the band a tiered chargeback target score falls in."""
    if score < 24.7:
        return "medium"
    if score < 46.1:
        return "watch"
    return "elevated"


def tiered_chargeback_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_chargeback_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_chargeback_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_warehouse_credit_rollups_for_target(items: list[WarehouseCreditRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_chargeback_targets_from_rollup(
    items: list[WarehouseCreditRollup],
) -> list[TieredChargebackTarget]:
    out: list[TieredChargebackTarget] = []
    for item in items:
        derived = new_tiered_chargeback_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_tiered_chargeback_target(item: TieredChargebackTarget) -> str:
    return classify_warehouse_credit_rollup(item.adjusted_value())
