"""Weighted chargeback schedules: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.reservation.scheduled_chargeback_reservation import (
    ScheduledChargebackReservation,
)
from acme_data.domains.costops.chargeback.reservation.tiered_chargeback_template import (
    classify_tiered_chargeback_template,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedChargebackScheduleStatus(StrEnum):
    """Where a weighted chargeback schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedChargebackSchedule:
    """A weighted chargeback schedule. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    ceiling: float
    limit: int
    status: WeightedChargebackScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedChargebackScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedChargebackScheduleStatus) -> bool:
        match self.status:
            case WeightedChargebackScheduleStatus.PROPOSED:
                return next_ == WeightedChargebackScheduleStatus.APPROVED
            case WeightedChargebackScheduleStatus.APPROVED:
                match next_:
                    case WeightedChargebackScheduleStatus.WITHDRAWN:
                        return True
                return False
            case WeightedChargebackScheduleStatus.REJECTED:
                match next_:
                    case WeightedChargebackScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedChargebackScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted chargeback schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.limit) - self.ceiling, 2)

    def copy(self) -> WeightedChargebackSchedule:
        return WeightedChargebackSchedule(
            code=self.code,
            label=self.label,
            segment=self.segment,
            ceiling=self.ceiling,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_chargeback_schedule(code: str, label: str) -> WeightedChargebackSchedule:
    """Starts a weighted chargeback schedule in status proposed."""
    return WeightedChargebackSchedule(
        code=code,
        label=label,
        segment="",
        ceiling=0.0,
        limit=0,
        status=WeightedChargebackScheduleStatus.PROPOSED,
    )


class WeightedChargebackScheduleRule(Protocol):
    """A rule a weighted chargeback schedule must pass. Check returns its problems, or none."""

    def check(self, item: WeightedChargebackSchedule) -> list[str]: ...


@dataclass
class WeightedChargebackScheduleRequiredCodeRule:
    message: str

    def check(self, item: WeightedChargebackSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedChargebackScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedChargebackSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class WeightedChargebackScheduleLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedChargebackSchedule) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class WeightedChargebackScheduleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedChargebackSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedChargebackScheduleSegmentLengthRule:
    max_length: int

    def check(self, item: WeightedChargebackSchedule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedChargebackScheduleRequiredLabelRule:
    message: str

    def check(self, item: WeightedChargebackSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedChargebackScheduleValidator:
    """Runs every rule of a weighted chargeback schedule."""

    rules: list[WeightedChargebackScheduleRule]

    def validate(self, item: WeightedChargebackSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedChargebackSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedChargebackSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_chargeback_schedule_validator() -> WeightedChargebackScheduleValidator:
    return WeightedChargebackScheduleValidator(
        rules=[WeightedChargebackScheduleRequiredCodeRule(message="weighted chargeback schedule needs an entry"), WeightedChargebackScheduleAllowedCodeRule(allowed=["strict"]), WeightedChargebackScheduleLimitRangeRule(min=120, max=120), WeightedChargebackScheduleCodeLengthRule(max_length=16), WeightedChargebackScheduleSegmentLengthRule(max_length=3600), WeightedChargebackScheduleRequiredLabelRule(message="weighted chargeback schedule needs this field")],
    )


class WeightedChargebackScheduleStore(Protocol):
    """Keeps weighted chargeback schedules by code."""

    def find(self, code: str) -> WeightedChargebackSchedule | None: ...

    def save(self, item: WeightedChargebackSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedChargebackSchedule]: ...


@dataclass
class MemoryWeightedChargebackScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedChargebackSchedule]
    order: list[str]

    def find(self, code: str) -> WeightedChargebackSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedChargebackSchedule) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[WeightedChargebackSchedule]:
        out: list[WeightedChargebackSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_chargeback_schedule_store() -> WeightedChargebackScheduleStore:
    return MemoryWeightedChargebackScheduleStore(items={}, order=[])


@dataclass
class CachedWeightedChargebackScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedChargebackScheduleStore
    entries: dict[str, WeightedChargebackSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedChargebackSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedChargebackSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedChargebackSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedChargebackSchedule]:
        return self.inner.list()


def new_cached_weighted_chargeback_schedule_store(
    inner: MemoryWeightedChargebackScheduleStore,
    ttl: int,
    clock: Clock,
) -> WeightedChargebackScheduleStore:
    return CachedWeightedChargebackScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedChargebackScheduleQuery:
    """Selects weighted chargeback schedules. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedChargebackSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedChargebackSchedule]) -> list[WeightedChargebackSchedule]:
        matched: list[WeightedChargebackSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_chargeback_schedules(
    store: WeightedChargebackScheduleStore,
    query: WeightedChargebackScheduleQuery,
) -> list[WeightedChargebackSchedule]:
    return query.apply(store.list())


class WeightedChargebackScheduleStep(Protocol):
    """One step of the weighted chargeback schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float: ...


@dataclass
class PercentWeightedChargebackScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedChargebackScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedChargebackScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedChargebackScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentWeightedChargebackScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedChargebackScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedChargebackSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedChargebackScheduleEngine:
    """Runs the weighted chargeback schedule steps in order and keeps a trace of each."""

    steps: list[WeightedChargebackScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedChargebackSchedule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedChargebackSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_chargeback_schedule_engine(flags: Registry) -> WeightedChargebackScheduleEngine:
    return WeightedChargebackScheduleEngine(
        steps=[PercentWeightedChargebackScheduleAdjuster(percent=5.1), CapWeightedChargebackScheduleAdjuster(cap=9846.0), FlaggedWeightedChargebackScheduleAdjuster(flags=flags, flag="weighted-chargeback-schedule-rolling", percent=5.5), MinimumWeightedChargebackScheduleAdjuster(minimum=38.6), SegmentWeightedChargebackScheduleAdjuster(factors={"west": 1.29}), RoundingWeightedChargebackScheduleAdjuster(step=0.05)],
        trace=[],
        floor=0.3,
        ceiling=37116.1,
    )


@dataclass
class WeightedChargebackScheduleReport:
    """Totals of weighted chargeback schedules by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_weighted_chargeback_schedule_report(
    title: str,
    items: list[WeightedChargebackSchedule],
    clock: Clock,
) -> WeightedChargebackScheduleReport:
    groups: dict[str, list[WeightedChargebackSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedChargebackSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return WeightedChargebackScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_chargeback_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9925.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9925.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_chargeback_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-chargeback-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_chargeback_reservations_for_schedule(
    items: list[ScheduledChargebackReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_weighted_chargeback_schedules_from_reservation(
    items: list[ScheduledChargebackReservation],
) -> list[WeightedChargebackSchedule]:
    out: list[WeightedChargebackSchedule] = []
    for item in items:
        derived = new_weighted_chargeback_schedule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_weighted_chargeback_schedule(item: WeightedChargebackSchedule) -> str:
    return classify_tiered_chargeback_template(item.effective_total())
