"""Strict consumer lag cycles: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictConsumerLagCycleStatus(StrEnum):
    """Where a strict consumer lag cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictConsumerLagCycle:
    """A strict consumer lag cycle. Its code is unique within a tenant."""

    code: str
    label: str
    model_id: str
    segment: str
    channel: str
    maximum: float
    created_at: int
    checksum: str
    feature_name: str
    quantity: int
    weight: float
    status: StrictConsumerLagCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsumerLagCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictConsumerLagCycleStatus) -> bool:
        match self.status:
            case StrictConsumerLagCycleStatus.PROPOSED:
                return next_ == StrictConsumerLagCycleStatus.REJECTED or next_ == StrictConsumerLagCycleStatus.WITHDRAWN
            case StrictConsumerLagCycleStatus.APPROVED:
                return next_ == StrictConsumerLagCycleStatus.REJECTED or next_ == StrictConsumerLagCycleStatus.WITHDRAWN
            case StrictConsumerLagCycleStatus.REJECTED:
                return next_ == StrictConsumerLagCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictConsumerLagCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consumer lag cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.quantity) * self.maximum, 2)

    def copy(self) -> StrictConsumerLagCycle:
        return StrictConsumerLagCycle(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            segment=self.segment,
            channel=self.channel,
            maximum=self.maximum,
            created_at=self.created_at,
            checksum=self.checksum,
            feature_name=self.feature_name,
            quantity=self.quantity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_consumer_lag_cycle(code: str, label: str) -> StrictConsumerLagCycle:
    """Starts a strict consumer lag cycle in status proposed."""
    return StrictConsumerLagCycle(
        code=code,
        label=label,
        model_id="",
        segment="",
        channel="",
        maximum=0.0,
        created_at=0,
        checksum="",
        feature_name="",
        quantity=0,
        weight=0.0,
        status=StrictConsumerLagCycleStatus.PROPOSED,
    )


class StrictConsumerLagCycleRule(Protocol):
    """A rule a strict consumer lag cycle must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsumerLagCycle) -> list[str]: ...


@dataclass
class StrictConsumerLagCycleCodePrefixRule:
    prefix: str

    def check(self, item: StrictConsumerLagCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictConsumerLagCycleCodeLengthRule:
    max_length: int

    def check(self, item: StrictConsumerLagCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsumerLagCycleRequiredCodeRule:
    message: str

    def check(self, item: StrictConsumerLagCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsumerLagCycleValidator:
    """Runs every rule of a strict consumer lag cycle."""

    rules: list[StrictConsumerLagCycleRule]

    def validate(self, item: StrictConsumerLagCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictConsumerLagCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsumerLagCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consumer_lag_cycle_validator() -> StrictConsumerLagCycleValidator:
    return StrictConsumerLagCycleValidator(
        rules=[StrictConsumerLagCycleCodePrefixRule(prefix="X"), StrictConsumerLagCycleCodeLengthRule(max_length=16), StrictConsumerLagCycleRequiredCodeRule(message="strict consumer lag cycle needs an entry")],
    )


class StrictConsumerLagCycleStore(Protocol):
    """Keeps strict consumer lag cycles by code."""

    def find(self, code: str) -> StrictConsumerLagCycle | None: ...

    def save(self, item: StrictConsumerLagCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsumerLagCycle]: ...


@dataclass
class MemoryStrictConsumerLagCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsumerLagCycle]
    order: list[str]

    def find(self, code: str) -> StrictConsumerLagCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsumerLagCycle) -> None:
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

    def list(self) -> list[StrictConsumerLagCycle]:
        out: list[StrictConsumerLagCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consumer_lag_cycle_store() -> StrictConsumerLagCycleStore:
    return MemoryStrictConsumerLagCycleStore(items={}, order=[])


@dataclass
class CachedStrictConsumerLagCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsumerLagCycleStore
    entries: dict[str, StrictConsumerLagCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsumerLagCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsumerLagCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsumerLagCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsumerLagCycle]:
        return self.inner.list()


def new_cached_strict_consumer_lag_cycle_store(
    inner: MemoryStrictConsumerLagCycleStore,
    ttl: int,
    clock: Clock,
) -> StrictConsumerLagCycleStore:
    return CachedStrictConsumerLagCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConsumerLagCycleQuery:
    """Selects strict consumer lag cycles. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsumerLagCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsumerLagCycle]) -> list[StrictConsumerLagCycle]:
        matched: list[StrictConsumerLagCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consumer_lag_cycles(
    store: StrictConsumerLagCycleStore,
    query: StrictConsumerLagCycleQuery,
) -> list[StrictConsumerLagCycle]:
    return query.apply(store.list())


class StrictConsumerLagCycleModifier(Protocol):
    """One step of the strict consumer lag cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float: ...


@dataclass
class FlaggedStrictConsumerLagCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictConsumerLagCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictConsumerLagCycleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class SegmentStrictConsumerLagCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictConsumerLagCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictConsumerLagCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictConsumerLagCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictConsumerLagCycleEngine:
    """Runs the strict consumer lag cycle steps in order and keeps a trace of each."""

    steps: list[StrictConsumerLagCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictConsumerLagCycle) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictConsumerLagCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_consumer_lag_cycle_engine(flags: Registry) -> StrictConsumerLagCycleEngine:
    return StrictConsumerLagCycleEngine(
        steps=[FlaggedStrictConsumerLagCycleAdjuster(flags=flags, flag="strict-consumer-lag-cycle-capped", percent=-8.0), CapStrictConsumerLagCycleAdjuster(cap=31370.0), StrictConsumerLagCycleWeightOffsetAdjuster(weight=1.84), SegmentStrictConsumerLagCycleAdjuster(factors={"central": 1.09}), TieredStrictConsumerLagCycleAdjuster(bounds=[217.0, 2937.0], rates=[0.91, 1.11]), PercentStrictConsumerLagCycleAdjuster(percent=7.4)],
        trace=[],
        floor=0.5,
        ceiling=73571.5,
    )


@dataclass
class StrictConsumerLagCycleView:
    """How screens and exports show a strict consumer lag cycle."""

    code_text: str
    label: str
    model_id: str
    segment_text: str
    channel: str
    maximum: str
    created_at: str
    checksum: str
    feature_name: str
    quantity: str
    weight: str
    status_label: str


def to_strict_consumer_lag_cycle_view(item: StrictConsumerLagCycle) -> StrictConsumerLagCycleView:
    return StrictConsumerLagCycleView(
        code_text=item.code,
        label=item.label,
        model_id=item.model_id,
        segment_text=item.segment,
        channel=truncate(item.channel, 40),
        maximum=format(item.maximum, ".2f"),
        created_at=str(item.created_at),
        checksum=item.checksum,
        feature_name=item.feature_name,
        quantity=str(item.quantity),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_consumer_lag_cycle_views(items: list[StrictConsumerLagCycle]) -> list[StrictConsumerLagCycleView]:
    views: list[StrictConsumerLagCycleView] = []
    for item in items:
        views.append(to_strict_consumer_lag_cycle_view(item))
    return views


def sum_strict_consumer_lag_cycle_view(view: StrictConsumerLagCycleView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_created_at = int(view.created_at)
    parsed_quantity = int(view.quantity)
    return parsed_maximum + float(parsed_created_at) + float(parsed_quantity)


@dataclass
class StrictConsumerLagCycleReport:
    """Totals of strict consumer lag cycles by segment."""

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


def build_strict_consumer_lag_cycle_report(
    title: str,
    items: list[StrictConsumerLagCycle],
    clock: Clock,
) -> StrictConsumerLagCycleReport:
    groups: dict[str, list[StrictConsumerLagCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConsumerLagCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return StrictConsumerLagCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_consumer_lag_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_consumer_lag_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-consumer-lag-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
