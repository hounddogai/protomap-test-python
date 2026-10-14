"""Weighted consumer lag slots: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.template.seasonal_partition_plan_threshold import (
    SeasonalPartitionPlanThreshold,
)
from acme_data.domains.streaming.partition_plan.template.weighted_partition_plan_slot import (
    weighted_partition_plan_slot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedConsumerLagSlotStatus(StrEnum):
    """Where a weighted consumer lag slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedConsumerLagSlot:
    """A weighted consumer lag slot as the consumer lag team keeps it."""

    code: str
    label: str
    notes: str
    summary: str
    pinned: bool
    reviewer: str
    owner_team: str
    phone: str
    margin: float
    duration_minutes: int
    feature_name: str
    status: WeightedConsumerLagSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagSlotStatus) -> bool:
        match self.status:
            case WeightedConsumerLagSlotStatus.DRAFT:
                return next_ == WeightedConsumerLagSlotStatus.CLOSED
            case WeightedConsumerLagSlotStatus.PENDING:
                return next_ == WeightedConsumerLagSlotStatus.ACTIVE or next_ == WeightedConsumerLagSlotStatus.SUSPENDED
            case WeightedConsumerLagSlotStatus.ACTIVE:
                return next_ == WeightedConsumerLagSlotStatus.SUSPENDED
            case WeightedConsumerLagSlotStatus.SUSPENDED:
                return next_ == WeightedConsumerLagSlotStatus.CLOSED
        return False

    def move_to(self, next_: WeightedConsumerLagSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted consumer lag slot'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.duration_minutes) * self.margin, 2)

    def copy(self) -> WeightedConsumerLagSlot:
        return WeightedConsumerLagSlot(
            code=self.code,
            label=self.label,
            notes=self.notes,
            summary=self.summary,
            pinned=self.pinned,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            phone=self.phone,
            margin=self.margin,
            duration_minutes=self.duration_minutes,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_consumer_lag_slot(code: str, label: str) -> WeightedConsumerLagSlot:
    """Starts a weighted consumer lag slot in status draft."""
    return WeightedConsumerLagSlot(
        code=code,
        label=label,
        notes="",
        summary="",
        pinned=False,
        reviewer="",
        owner_team="",
        phone="",
        margin=0.0,
        duration_minutes=0,
        feature_name="",
        status=WeightedConsumerLagSlotStatus.DRAFT,
    )


class WeightedConsumerLagSlotRule(Protocol):
    """A rule a weighted consumer lag slot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsumerLagSlot) -> list[str]: ...


@dataclass
class WeightedConsumerLagSlotNotesLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagSlot) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagSlotMarginRangeRule:
    min: float
    max: float

    def check(self, item: WeightedConsumerLagSlot) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsumerLagSlotRequiredSummaryRule:
    message: str

    def check(self, item: WeightedConsumerLagSlot) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsumerLagSlotLabelLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagSlotValidator:
    """Runs every rule of a weighted consumer lag slot."""

    rules: list[WeightedConsumerLagSlotRule]

    def validate(self, item: WeightedConsumerLagSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsumerLagSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsumerLagSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consumer_lag_slot_validator() -> WeightedConsumerLagSlotValidator:
    return WeightedConsumerLagSlotValidator(
        rules=[WeightedConsumerLagSlotNotesLengthRule(max_length=32), WeightedConsumerLagSlotMarginRangeRule(min=5.6, max=3340.0), WeightedConsumerLagSlotRequiredSummaryRule(message="weighted consumer lag slot needs a value"), WeightedConsumerLagSlotLabelLengthRule(max_length=1000)],
    )


class WeightedConsumerLagSlotStore(Protocol):
    """Keeps weighted consumer lag slots by code."""

    def find(self, code: str) -> WeightedConsumerLagSlot | None: ...

    def save(self, item: WeightedConsumerLagSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsumerLagSlot]: ...


@dataclass
class MemoryWeightedConsumerLagSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsumerLagSlot]
    order: list[str]

    def find(self, code: str) -> WeightedConsumerLagSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsumerLagSlot) -> None:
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

    def list(self) -> list[WeightedConsumerLagSlot]:
        out: list[WeightedConsumerLagSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consumer_lag_slot_store() -> WeightedConsumerLagSlotStore:
    return MemoryWeightedConsumerLagSlotStore(items={}, order=[])


@dataclass
class CachedWeightedConsumerLagSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsumerLagSlotStore
    entries: dict[str, WeightedConsumerLagSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsumerLagSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsumerLagSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsumerLagSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsumerLagSlot]:
        return self.inner.list()


def new_cached_weighted_consumer_lag_slot_store(
    inner: MemoryWeightedConsumerLagSlotStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsumerLagSlotStore:
    return CachedWeightedConsumerLagSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsumerLagSlotQuery:
    """Selects weighted consumer lag slots. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsumerLagSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsumerLagSlot]) -> list[WeightedConsumerLagSlot]:
        matched: list[WeightedConsumerLagSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consumer_lag_slots(
    store: WeightedConsumerLagSlotStore,
    query: WeightedConsumerLagSlotQuery,
) -> list[WeightedConsumerLagSlot]:
    return query.apply(store.list())


class WeightedConsumerLagSlotStep(Protocol):
    """One step of the weighted consumer lag slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsumerLagSlot, value: float) -> float: ...


@dataclass
class FlaggedWeightedConsumerLagSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConsumerLagSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedConsumerLagSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConsumerLagSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamWeightedConsumerLagSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: WeightedConsumerLagSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedConsumerLagSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedConsumerLagSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedConsumerLagSlotEngine:
    """Runs the weighted consumer lag slot steps in order and keeps a trace of each."""

    steps: list[WeightedConsumerLagSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedConsumerLagSlot) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[WeightedConsumerLagSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_consumer_lag_slot_engine(flags: Registry) -> WeightedConsumerLagSlotEngine:
    return WeightedConsumerLagSlotEngine(
        steps=[FlaggedWeightedConsumerLagSlotAdjuster(flags=flags, flag="weighted-consumer-lag-slot-default", percent=-6.2), RoundingWeightedConsumerLagSlotAdjuster(step=0.1), OwnerTeamWeightedConsumerLagSlotAdjuster(factors={"east": 0.99, "online": 0.88, "central": 0.99}), TieredWeightedConsumerLagSlotAdjuster(bounds=[3517.0, 3784.0, 9316.0], rates=[1.09, 1.19, 1.09])],
        trace=[],
        floor=3.2,
        ceiling=24146.1,
    )


@dataclass
class WeightedConsumerLagSlotView:
    """How screens and exports show a weighted consumer lag slot."""

    code_text: str
    label: str
    notes: str
    summary: str
    pinned: str
    reviewer: str
    owner_team_text: str
    phone_text: str
    margin_text: str
    duration_minutes: str
    feature_name_text: str
    status_label: str


def to_weighted_consumer_lag_slot_view(item: WeightedConsumerLagSlot) -> WeightedConsumerLagSlotView:
    return WeightedConsumerLagSlotView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 64),
        notes=item.notes,
        summary=item.summary,
        pinned=f"{item.pinned}",
        reviewer=item.reviewer,
        owner_team_text=item.owner_team,
        phone_text=truncate(item.phone, 120),
        margin_text=format(item.margin, ".2f"),
        duration_minutes=str(item.duration_minutes),
        feature_name_text=truncate(item.feature_name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consumer_lag_slot_views(items: list[WeightedConsumerLagSlot]) -> list[WeightedConsumerLagSlotView]:
    views: list[WeightedConsumerLagSlotView] = []
    for item in items:
        views.append(to_weighted_consumer_lag_slot_view(item))
    return views


def sum_weighted_consumer_lag_slot_view(view: WeightedConsumerLagSlotView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_margin + float(parsed_duration_minutes)


@dataclass
class WeightedConsumerLagSlotReport:
    """Totals of weighted consumer lag slots by owner team."""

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


def build_weighted_consumer_lag_slot_report(
    title: str,
    items: list[WeightedConsumerLagSlot],
    clock: Clock,
) -> WeightedConsumerLagSlotReport:
    groups: dict[str, list[WeightedConsumerLagSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedConsumerLagSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return WeightedConsumerLagSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedConsumerLagSlotManager:
    """Moves weighted consumer lag slots through their life cycle and keeps a journal of what it did."""

    store: WeightedConsumerLagSlotStore
    validator: WeightedConsumerLagSlotValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConsumerLagSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConsumerLagSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConsumerLagSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_consumer_lag_slot_manager(
    store: WeightedConsumerLagSlotStore,
    clock: Clock,
    flags: Registry,
) -> WeightedConsumerLagSlotManager:
    return WeightedConsumerLagSlotManager(
        store=store,
        validator=default_weighted_consumer_lag_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_consumer_lag_slot_engine(flags),
    )


def classify_weighted_consumer_lag_slot(score: float) -> str:
    """Names the band a weighted consumer lag slot score falls in."""
    if score < 27.3:
        return "medium"
    if score < 71.8:
        return "minimal"
    if score < 93.4:
        return "high"
    return "elevated"


def weighted_consumer_lag_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_seasonal_partition_plan_thresholds_for_slot(
    items: list[SeasonalPartitionPlanThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_weighted_consumer_lag_slots_from_threshold(
    items: list[SeasonalPartitionPlanThreshold],
) -> list[WeightedConsumerLagSlot]:
    out: list[WeightedConsumerLagSlot] = []
    for item in items:
        derived = new_weighted_consumer_lag_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_weighted_consumer_lag_slot(item: WeightedConsumerLagSlot) -> float:
    return weighted_partition_plan_slot_weight(5, True)
