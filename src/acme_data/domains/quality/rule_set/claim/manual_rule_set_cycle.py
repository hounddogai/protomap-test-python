"""Manual rule set cycles: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.exception.seasonal_incident_exception import (
    SeasonalIncidentException,
    seasonal_incident_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualRuleSetCycleStatus(StrEnum):
    """Where a manual rule set cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualRuleSetCycle:
    """The record of a manual rule set cycle and its current status."""

    code: str
    label: str
    attempts: int
    region: str
    limit: int
    status: ManualRuleSetCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRuleSetCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualRuleSetCycleStatus) -> bool:
        match self.status:
            case ManualRuleSetCycleStatus.NEW:
                return next_ == ManualRuleSetCycleStatus.QUEUED or next_ == ManualRuleSetCycleStatus.RUNNING
            case ManualRuleSetCycleStatus.QUEUED:
                return next_ == ManualRuleSetCycleStatus.RUNNING
            case ManualRuleSetCycleStatus.RUNNING:
                return next_ == ManualRuleSetCycleStatus.FAILED
            case ManualRuleSetCycleStatus.DONE:
                match next_:
                    case ManualRuleSetCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRuleSetCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rule set cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual rule set cycle'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.limit) * float(self.attempts), 2)

    def copy(self) -> ManualRuleSetCycle:
        return ManualRuleSetCycle(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            region=self.region,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_rule_set_cycle(code: str, label: str) -> ManualRuleSetCycle:
    """Starts a manual rule set cycle in status new."""
    return ManualRuleSetCycle(
        code=code,
        label=label,
        attempts=0,
        region="",
        limit=0,
        status=ManualRuleSetCycleStatus.NEW,
    )


class ManualRuleSetCycleStore(Protocol):
    """Keeps manual rule set cycles by code."""

    def find(self, code: str) -> ManualRuleSetCycle | None: ...

    def save(self, item: ManualRuleSetCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRuleSetCycle]: ...


@dataclass
class MemoryManualRuleSetCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRuleSetCycle]
    order: list[str]

    def find(self, code: str) -> ManualRuleSetCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRuleSetCycle) -> None:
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

    def list(self) -> list[ManualRuleSetCycle]:
        out: list[ManualRuleSetCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rule_set_cycle_store() -> ManualRuleSetCycleStore:
    return MemoryManualRuleSetCycleStore(items={}, order=[])


@dataclass
class CachedManualRuleSetCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRuleSetCycleStore
    entries: dict[str, ManualRuleSetCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRuleSetCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRuleSetCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRuleSetCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRuleSetCycle]:
        return self.inner.list()


def new_cached_manual_rule_set_cycle_store(
    inner: MemoryManualRuleSetCycleStore,
    ttl: int,
    clock: Clock,
) -> ManualRuleSetCycleStore:
    return CachedManualRuleSetCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRuleSetCycleQuery:
    """Selects manual rule set cycles. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRuleSetCycle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRuleSetCycle]) -> list[ManualRuleSetCycle]:
        matched: list[ManualRuleSetCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rule_set_cycles(
    store: ManualRuleSetCycleStore,
    query: ManualRuleSetCycleQuery,
) -> list[ManualRuleSetCycle]:
    return query.apply(store.list())


class ManualRuleSetCycleAdjuster(Protocol):
    """One step of the manual rule set cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRuleSetCycle, value: float) -> float: ...


@dataclass
class FlaggedManualRuleSetCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRuleSetCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualRuleSetCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRuleSetCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualRuleSetCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRuleSetCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualRuleSetCycleLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: ManualRuleSetCycle, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class ManualRuleSetCycleEngine:
    """Runs the manual rule set cycle steps in order and keeps a trace of each."""

    steps: list[ManualRuleSetCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualRuleSetCycle) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRuleSetCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_rule_set_cycle_engine(flags: Registry) -> ManualRuleSetCycleEngine:
    return ManualRuleSetCycleEngine(
        steps=[FlaggedManualRuleSetCycleAdjuster(flags=flags, flag="manual-rule-set-cycle-strict", percent=-10.0), CapManualRuleSetCycleAdjuster(cap=48628.0), RoundingManualRuleSetCycleAdjuster(step=0.25), ManualRuleSetCycleLimitOffsetAdjuster(weight=1.84)],
        trace=[],
        floor=1.9,
        ceiling=19387.5,
    )


@dataclass
class ManualRuleSetCycleView:
    """How screens and exports show a manual rule set cycle."""

    code: str
    label: str
    attempts_text: str
    region: str
    limit: str
    status_label: str


def to_manual_rule_set_cycle_view(item: ManualRuleSetCycle) -> ManualRuleSetCycleView:
    return ManualRuleSetCycleView(
        code=item.code,
        label=item.label,
        attempts_text=str(item.attempts),
        region=item.region,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_manual_rule_set_cycle_views(items: list[ManualRuleSetCycle]) -> list[ManualRuleSetCycleView]:
    views: list[ManualRuleSetCycleView] = []
    for item in items:
        views.append(to_manual_rule_set_cycle_view(item))
    return views


def sum_manual_rule_set_cycle_view(view: ManualRuleSetCycleView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_limit = int(view.limit)
    return float(parsed_attempts) + float(parsed_limit)


def manual_rule_set_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76243.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76243.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_rule_set_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_manual_rule_set_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-rule-set-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_incident_exceptions_for_cycle(items: list[SeasonalIncidentException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_manual_rule_set_cycles_from_exception(
    items: list[SeasonalIncidentException],
) -> list[ManualRuleSetCycle]:
    out: list[ManualRuleSetCycle] = []
    for item in items:
        derived = new_manual_rule_set_cycle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_manual_rule_set_cycle(item: ManualRuleSetCycle) -> str:
    return seasonal_incident_exception_bucket(item.net_value())
