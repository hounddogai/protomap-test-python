"""Global measure cycles: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.estimate.join_path_summary import (
    JoinPathSummary,
    join_path_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalMeasureCycleStatus(StrEnum):
    """Where a global measure cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalMeasureCycle:
    """One global measure cycle, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    ends_at: int
    active: bool
    weight: float
    segment: str
    status: GlobalMeasureCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMeasureCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalMeasureCycleStatus) -> bool:
        match self.status:
            case GlobalMeasureCycleStatus.OPEN:
                return next_ == GlobalMeasureCycleStatus.IN_REVIEW or next_ == GlobalMeasureCycleStatus.REOPENED
            case GlobalMeasureCycleStatus.IN_REVIEW:
                return next_ == GlobalMeasureCycleStatus.REOPENED or next_ == GlobalMeasureCycleStatus.ARCHIVED
            case GlobalMeasureCycleStatus.RESOLVED:
                return next_ == GlobalMeasureCycleStatus.ARCHIVED
            case GlobalMeasureCycleStatus.REOPENED:
                return next_ == GlobalMeasureCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalMeasureCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global measure cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(self.weight - float(self.ends_at), 2)

    def copy(self) -> GlobalMeasureCycle:
        return GlobalMeasureCycle(
            code=self.code,
            label=self.label,
            drift=self.drift,
            ends_at=self.ends_at,
            active=self.active,
            weight=self.weight,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_measure_cycle(code: str, label: str) -> GlobalMeasureCycle:
    """Starts a global measure cycle in status open."""
    return GlobalMeasureCycle(
        code=code,
        label=label,
        drift=0.0,
        ends_at=0,
        active=False,
        weight=0.0,
        segment="",
        status=GlobalMeasureCycleStatus.OPEN,
    )


class GlobalMeasureCycleRule(Protocol):
    """A rule a global measure cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMeasureCycle) -> list[str]: ...


@dataclass
class GlobalMeasureCycleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMeasureCycle) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMeasureCycleDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMeasureCycle) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlobalMeasureCycleActiveGuardRule:
    limit: float

    def check(self, item: GlobalMeasureCycle) -> list[str]:
        if item.active and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while active"]
        return []


@dataclass
class GlobalMeasureCycleValidator:
    """Runs every rule of a global measure cycle."""

    rules: list[GlobalMeasureCycleRule]

    def validate(self, item: GlobalMeasureCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMeasureCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMeasureCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_measure_cycle_validator() -> GlobalMeasureCycleValidator:
    return GlobalMeasureCycleValidator(
        rules=[GlobalMeasureCycleEndsAtRangeRule(min=32, max=32), GlobalMeasureCycleDriftRangeRule(min=1.2, max=4593.2), GlobalMeasureCycleActiveGuardRule(limit=1.0)],
    )


class GlobalMeasureCycleStore(Protocol):
    """Keeps global measure cycles by code."""

    def find(self, code: str) -> GlobalMeasureCycle | None: ...

    def save(self, item: GlobalMeasureCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMeasureCycle]: ...


@dataclass
class MemoryGlobalMeasureCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMeasureCycle]
    order: list[str]

    def find(self, code: str) -> GlobalMeasureCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMeasureCycle) -> None:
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

    def list(self) -> list[GlobalMeasureCycle]:
        out: list[GlobalMeasureCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_measure_cycle_store() -> GlobalMeasureCycleStore:
    return MemoryGlobalMeasureCycleStore(items={}, order=[])


@dataclass
class CachedGlobalMeasureCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMeasureCycleStore
    entries: dict[str, GlobalMeasureCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMeasureCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMeasureCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMeasureCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMeasureCycle]:
        return self.inner.list()


def new_cached_global_measure_cycle_store(
    inner: MemoryGlobalMeasureCycleStore,
    ttl: int,
    clock: Clock,
) -> GlobalMeasureCycleStore:
    return CachedGlobalMeasureCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMeasureCycleQuery:
    """Selects global measure cycles. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMeasureCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMeasureCycle]) -> list[GlobalMeasureCycle]:
        matched: list[GlobalMeasureCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_measure_cycles(
    store: GlobalMeasureCycleStore,
    query: GlobalMeasureCycleQuery,
) -> list[GlobalMeasureCycle]:
    return query.apply(store.list())


class GlobalMeasureCycleAdjuster(Protocol):
    """One step of the global measure cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMeasureCycle, value: float) -> float: ...


@dataclass
class TieredGlobalMeasureCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalMeasureCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalMeasureCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMeasureCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalMeasureCycleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GlobalMeasureCycle, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedGlobalMeasureCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalMeasureCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalMeasureCycleEngine:
    """Runs the global measure cycle steps in order and keeps a trace of each."""

    steps: list[GlobalMeasureCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalMeasureCycle) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[GlobalMeasureCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_measure_cycle_engine(flags: Registry) -> GlobalMeasureCycleEngine:
    return GlobalMeasureCycleEngine(
        steps=[TieredGlobalMeasureCycleAdjuster(bounds=[2322.0, 6307.0, 6955.0, 9226.0], rates=[0.96, 0.94, 0.87, 0.81]), CapGlobalMeasureCycleAdjuster(cap=44036.0), GlobalMeasureCycleEndsAtOffsetAdjuster(weight=0.15), FlaggedGlobalMeasureCycleAdjuster(flags=flags, flag="global-measure-cycle-global", percent=-2.1)],
        trace=[],
        floor=4.6,
        ceiling=74577.4,
    )


@dataclass
class GlobalMeasureCycleView:
    """How screens and exports show a global measure cycle."""

    code: str
    label: str
    drift_text: str
    ends_at: str
    active_text: str
    weight_text: str
    segment: str
    status_label: str


def to_global_measure_cycle_view(item: GlobalMeasureCycle) -> GlobalMeasureCycleView:
    return GlobalMeasureCycleView(
        code=truncate(item.code, 64),
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        ends_at=str(item.ends_at),
        active_text=f"{item.active}",
        weight_text=format(item.weight, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_global_measure_cycle_views(items: list[GlobalMeasureCycle]) -> list[GlobalMeasureCycleView]:
    views: list[GlobalMeasureCycleView] = []
    for item in items:
        views.append(to_global_measure_cycle_view(item))
    return views


def sum_global_measure_cycle_view(view: GlobalMeasureCycleView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_ends_at = int(view.ends_at)
    parsed_weight = float(view.weight_text)
    return parsed_drift + float(parsed_ends_at) + parsed_weight


@dataclass
class GlobalMeasureCycleReport:
    """Totals of global measure cycles by segment."""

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


def build_global_measure_cycle_report(
    title: str,
    items: list[GlobalMeasureCycle],
    clock: Clock,
) -> GlobalMeasureCycleReport:
    groups: dict[str, list[GlobalMeasureCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalMeasureCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalMeasureCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalMeasureCycleManager:
    """Moves global measure cycles through their life cycle and keeps a journal of what it did."""

    store: GlobalMeasureCycleStore
    validator: GlobalMeasureCycleValidator
    clock: Clock
    journal: list[str]
    engine: GlobalMeasureCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global measure cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalMeasureCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global measure cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalMeasureCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global measure cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_measure_cycle_manager(
    store: GlobalMeasureCycleStore,
    clock: Clock,
    flags: Registry,
) -> GlobalMeasureCycleManager:
    return GlobalMeasureCycleManager(
        store=store,
        validator=default_global_measure_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_global_measure_cycle_engine(flags),
    )


def global_measure_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_global_measure_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-measure-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_measure_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47022.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47022.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_join_path_summaries_for_cycle(items: list[JoinPathSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_global_measure_cycles_from_summary(items: list[JoinPathSummary]) -> list[GlobalMeasureCycle]:
    out: list[GlobalMeasureCycle] = []
    for item in items:
        derived = new_global_measure_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_global_measure_cycle(item: GlobalMeasureCycle) -> str:
    return join_path_summary_bucket(item.weighted_value())
