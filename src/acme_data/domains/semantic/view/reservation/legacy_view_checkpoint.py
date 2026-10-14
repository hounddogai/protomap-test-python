"""Legacy view checkpoints: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.reservation.global_query_plan_reservation import (
    GlobalQueryPlanReservation,
)
from acme_data.domains.semantic.query_plan.reservation.weighted_query_plan_variance import (
    classify_weighted_query_plan_variance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyViewCheckpointStatus(StrEnum):
    """Where a legacy view checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyViewCheckpoint:
    """A legacy view checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    owner_team: str
    score: float
    column: str
    owner_id: str
    capacity: int
    threshold: float
    notes: str
    status: LegacyViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyViewCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyViewCheckpointStatus) -> bool:
        match self.status:
            case LegacyViewCheckpointStatus.IDLE:
                match next_:
                    case LegacyViewCheckpointStatus.STOPPED:
                        return True
                return False
            case LegacyViewCheckpointStatus.WARMING:
                match next_:
                    case LegacyViewCheckpointStatus.STOPPED:
                        return True
                return False
            case LegacyViewCheckpointStatus.READY:
                match next_:
                    case LegacyViewCheckpointStatus.DRAINING | LegacyViewCheckpointStatus.STOPPED:
                        return True
                return False
            case LegacyViewCheckpointStatus.DRAINING:
                match next_:
                    case LegacyViewCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(self.threshold * self.score, 2)

    def copy(self) -> LegacyViewCheckpoint:
        return LegacyViewCheckpoint(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            score=self.score,
            column=self.column,
            owner_id=self.owner_id,
            capacity=self.capacity,
            threshold=self.threshold,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_view_checkpoint(code: str, label: str) -> LegacyViewCheckpoint:
    """Starts a legacy view checkpoint in status idle."""
    return LegacyViewCheckpoint(
        code=code,
        label=label,
        updated_at=0,
        owner_team="",
        score=0.0,
        column="",
        owner_id="",
        capacity=0,
        threshold=0.0,
        notes="",
        status=LegacyViewCheckpointStatus.IDLE,
    )


class LegacyViewCheckpointRule(Protocol):
    """A rule a legacy view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LegacyViewCheckpoint) -> list[str]: ...


@dataclass
class LegacyViewCheckpointUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyViewCheckpoint) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyViewCheckpointColumnLengthRule:
    max_length: int

    def check(self, item: LegacyViewCheckpoint) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyViewCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: LegacyViewCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyViewCheckpointOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyViewCheckpoint) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyViewCheckpointRequiredOwnerTeamRule:
    message: str

    def check(self, item: LegacyViewCheckpoint) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyViewCheckpointCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyViewCheckpoint) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyViewCheckpointValidator:
    """Runs every rule of a legacy view checkpoint."""

    rules: list[LegacyViewCheckpointRule]

    def validate(self, item: LegacyViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_view_checkpoint_validator() -> LegacyViewCheckpointValidator:
    return LegacyViewCheckpointValidator(
        rules=[LegacyViewCheckpointUpdatedAtRangeRule(min=64, max=255), LegacyViewCheckpointColumnLengthRule(max_length=64), LegacyViewCheckpointCodePrefixRule(prefix="X"), LegacyViewCheckpointOwnerTeamLengthRule(max_length=80), LegacyViewCheckpointRequiredOwnerTeamRule(message="legacy view checkpoint needs this field"), LegacyViewCheckpointCapacityRangeRule(min=16, max=80)],
    )


class LegacyViewCheckpointModifier(Protocol):
    """One step of the legacy view checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float: ...


@dataclass
class OwnerTeamLegacyViewCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyViewCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyViewCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyViewCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyViewCheckpointUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapLegacyViewCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyViewCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyViewCheckpointEngine:
    """Runs the legacy view checkpoint steps in order and keeps a trace of each."""

    steps: list[LegacyViewCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyViewCheckpoint) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[LegacyViewCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_view_checkpoint_engine(flags: Registry) -> LegacyViewCheckpointEngine:
    return LegacyViewCheckpointEngine(
        steps=[OwnerTeamLegacyViewCheckpointAdjuster(factors={"retail": 1.03, "online": 0.78, "central": 0.76}), TieredLegacyViewCheckpointAdjuster(bounds=[701.0, 5282.0], rates=[0.9, 1.14]), FlaggedLegacyViewCheckpointAdjuster(flags=flags, flag="legacy-view-checkpoint-fallback", percent=-1.9), RoundingLegacyViewCheckpointAdjuster(step=1.0), LegacyViewCheckpointUpdatedAtOffsetAdjuster(weight=1.41), CapLegacyViewCheckpointAdjuster(cap=22845.0)],
        trace=[],
        floor=4.8,
        ceiling=88482.4,
    )


@dataclass
class LegacyViewCheckpointReport:
    """Totals of legacy view checkpoints by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_legacy_view_checkpoint_report(
    title: str,
    items: list[LegacyViewCheckpoint],
    clock: Clock,
) -> LegacyViewCheckpointReport:
    groups: dict[str, list[LegacyViewCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyViewCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return LegacyViewCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_view_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_view_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_global_query_plan_reservations_for_checkpoint(
    items: list[GlobalQueryPlanReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_legacy_view_checkpoints_from_reservation(
    items: list[GlobalQueryPlanReservation],
) -> list[LegacyViewCheckpoint]:
    out: list[LegacyViewCheckpoint] = []
    for item in items:
        derived = new_legacy_view_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_legacy_view_checkpoint(item: LegacyViewCheckpoint) -> str:
    return classify_weighted_query_plan_variance(item.net_load())
