"""Tiered audit cycles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredAuditCycleStatus(StrEnum):
    """Where a tiered audit cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredAuditCycle:
    """A tiered audit cycle. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    external_ref: str
    floor_value: float
    window_days: int
    unit: str
    active: bool
    model_id: str
    locale: str
    feature_name: str
    status: TieredAuditCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAuditCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredAuditCycleStatus) -> bool:
        match self.status:
            case TieredAuditCycleStatus.PLANNED:
                match next_:
                    case TieredAuditCycleStatus.COMPLETED | TieredAuditCycleStatus.CANCELLED:
                        return True
                return False
            case TieredAuditCycleStatus.SCHEDULED:
                match next_:
                    case TieredAuditCycleStatus.CANCELLED:
                        return True
                return False
            case TieredAuditCycleStatus.IN_PROGRESS:
                return next_ == TieredAuditCycleStatus.COMPLETED or next_ == TieredAuditCycleStatus.CANCELLED
            case TieredAuditCycleStatus.COMPLETED:
                match next_:
                    case TieredAuditCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredAuditCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered audit cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(self.floor_value + float(self.window_days), 2)

    def copy(self) -> TieredAuditCycle:
        return TieredAuditCycle(
            code=self.code,
            label=self.label,
            partition=self.partition,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            window_days=self.window_days,
            unit=self.unit,
            active=self.active,
            model_id=self.model_id,
            locale=self.locale,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_audit_cycle(code: str, label: str) -> TieredAuditCycle:
    """Starts a tiered audit cycle in status planned."""
    return TieredAuditCycle(
        code=code,
        label=label,
        partition="",
        external_ref="",
        floor_value=0.0,
        window_days=0,
        unit="",
        active=False,
        model_id="",
        locale="",
        feature_name="",
        status=TieredAuditCycleStatus.PLANNED,
    )


class TieredAuditCycleRule(Protocol):
    """A rule a tiered audit cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredAuditCycle) -> list[str]: ...


@dataclass
class TieredAuditCycleActiveGuardRule:
    limit: float

    def check(self, item: TieredAuditCycle) -> list[str]:
        if item.active and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while active"]
        return []


@dataclass
class TieredAuditCycleCodePrefixRule:
    prefix: str

    def check(self, item: TieredAuditCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredAuditCycleRequiredCodeRule:
    message: str

    def check(self, item: TieredAuditCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAuditCycleValidator:
    """Runs every rule of a tiered audit cycle."""

    rules: list[TieredAuditCycleRule]

    def validate(self, item: TieredAuditCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredAuditCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAuditCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_audit_cycle_validator() -> TieredAuditCycleValidator:
    return TieredAuditCycleValidator(
        rules=[TieredAuditCycleActiveGuardRule(limit=1.3), TieredAuditCycleCodePrefixRule(prefix="REF"), TieredAuditCycleRequiredCodeRule(message="tiered audit cycle needs this field")],
    )


class TieredAuditCycleModifier(Protocol):
    """One step of the tiered audit cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAuditCycle, value: float) -> float: ...


@dataclass
class TieredTieredAuditCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredAuditCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredAuditCycleFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: TieredAuditCycle, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapTieredAuditCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredAuditCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredAuditCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredAuditCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTieredAuditCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredAuditCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitTieredAuditCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredAuditCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAuditCycleEngine:
    """Runs the tiered audit cycle steps in order and keeps a trace of each."""

    steps: list[TieredAuditCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredAuditCycle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredAuditCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_audit_cycle_engine(flags: Registry) -> TieredAuditCycleEngine:
    return TieredAuditCycleEngine(
        steps=[TieredTieredAuditCycleAdjuster(bounds=[3270.0, 4485.0, 6734.0], rates=[1.04, 0.92, 1.03]), TieredAuditCycleFloorValueOffsetAdjuster(weight=0.37), CapTieredAuditCycleAdjuster(cap=32934.0), MinimumTieredAuditCycleAdjuster(minimum=13.3), FlaggedTieredAuditCycleAdjuster(flags=flags, flag="tiered-audit-cycle-pending", percent=-1.6), UnitTieredAuditCycleAdjuster(factors={"retail": 1.3})],
        trace=[],
        floor=3.7,
        ceiling=10320.9,
    )


@dataclass
class TieredAuditCycleReport:
    """Totals of tiered audit cycles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_tiered_audit_cycle_report(
    title: str,
    items: list[TieredAuditCycle],
    clock: Clock,
) -> TieredAuditCycleReport:
    groups: dict[str, list[TieredAuditCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredAuditCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return TieredAuditCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_audit_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def tiered_audit_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_tiered_audit_cycle(score: float) -> str:
    """Names the band a tiered audit cycle score falls in."""
    if score < 15.2:
        return "low"
    if score < 51.8:
        return "high"
    if score < 90.5:
        return "elevated"
    if score < 94.9:
        return "watch"
    return "medium"


def merge_tiered_audit_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
