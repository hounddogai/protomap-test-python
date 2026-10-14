"""Scheduled budget snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledBudgetSnapshotStatus(StrEnum):
    """Where a scheduled budget snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledBudgetSnapshot:
    """A scheduled budget snapshot as the budget team keeps it."""

    code: str
    title: str
    threshold: float
    rate: float
    priority: int
    ends_at: int
    revision: int
    capacity: int
    status: ScheduledBudgetSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBudgetSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledBudgetSnapshotStatus) -> bool:
        match self.status:
            case ScheduledBudgetSnapshotStatus.PROPOSED:
                match next_:
                    case ScheduledBudgetSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledBudgetSnapshotStatus.APPROVED:
                return next_ == ScheduledBudgetSnapshotStatus.WITHDRAWN
            case ScheduledBudgetSnapshotStatus.REJECTED:
                return next_ == ScheduledBudgetSnapshotStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledBudgetSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled budget snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.threshold + float(self.priority), 2)

    def copy(self) -> ScheduledBudgetSnapshot:
        return ScheduledBudgetSnapshot(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            rate=self.rate,
            priority=self.priority,
            ends_at=self.ends_at,
            revision=self.revision,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_budget_snapshot(code: str, title: str) -> ScheduledBudgetSnapshot:
    """Starts a scheduled budget snapshot in status proposed."""
    return ScheduledBudgetSnapshot(
        code=code,
        title=title,
        threshold=0.0,
        rate=0.0,
        priority=0,
        ends_at=0,
        revision=0,
        capacity=0,
        status=ScheduledBudgetSnapshotStatus.PROPOSED,
    )


class ScheduledBudgetSnapshotRule(Protocol):
    """A rule a scheduled budget snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBudgetSnapshot) -> list[str]: ...


@dataclass
class ScheduledBudgetSnapshotRequiredTitleRule:
    message: str

    def check(self, item: ScheduledBudgetSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBudgetSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledBudgetSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBudgetSnapshotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledBudgetSnapshot) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledBudgetSnapshotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledBudgetSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ScheduledBudgetSnapshotRequiredCodeRule:
    message: str

    def check(self, item: ScheduledBudgetSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBudgetSnapshotValidator:
    """Runs every rule of a scheduled budget snapshot."""

    rules: list[ScheduledBudgetSnapshotRule]

    def validate(self, item: ScheduledBudgetSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledBudgetSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBudgetSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_budget_snapshot_validator() -> ScheduledBudgetSnapshotValidator:
    return ScheduledBudgetSnapshotValidator(
        rules=[ScheduledBudgetSnapshotRequiredTitleRule(message="scheduled budget snapshot needs this field"), ScheduledBudgetSnapshotTitleLengthRule(max_length=86400), ScheduledBudgetSnapshotThresholdRangeRule(min=0.3, max=191.1), ScheduledBudgetSnapshotAllowedTitleRule(allowed=["fallback"]), ScheduledBudgetSnapshotRequiredCodeRule(message="scheduled budget snapshot needs this field")],
    )


class ScheduledBudgetSnapshotStore(Protocol):
    """Keeps scheduled budget snapshots by code."""

    def find(self, code: str) -> ScheduledBudgetSnapshot | None: ...

    def save(self, item: ScheduledBudgetSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBudgetSnapshot]: ...


@dataclass
class MemoryScheduledBudgetSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBudgetSnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledBudgetSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBudgetSnapshot) -> None:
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

    def list(self) -> list[ScheduledBudgetSnapshot]:
        out: list[ScheduledBudgetSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_budget_snapshot_store() -> ScheduledBudgetSnapshotStore:
    return MemoryScheduledBudgetSnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledBudgetSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBudgetSnapshotStore
    entries: dict[str, ScheduledBudgetSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBudgetSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBudgetSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBudgetSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBudgetSnapshot]:
        return self.inner.list()


def new_cached_scheduled_budget_snapshot_store(
    inner: MemoryScheduledBudgetSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBudgetSnapshotStore:
    return CachedScheduledBudgetSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBudgetSnapshotQuery:
    """Selects scheduled budget snapshots. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBudgetSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBudgetSnapshot]) -> list[ScheduledBudgetSnapshot]:
        matched: list[ScheduledBudgetSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_budget_snapshots(
    store: ScheduledBudgetSnapshotStore,
    query: ScheduledBudgetSnapshotQuery,
) -> list[ScheduledBudgetSnapshot]:
    return query.apply(store.list())


class ScheduledBudgetSnapshotFactor(Protocol):
    """One step of the scheduled budget snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledBudgetSnapshot, value: float) -> float: ...


@dataclass
class RoundingScheduledBudgetSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledBudgetSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledBudgetSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledBudgetSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleScheduledBudgetSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledBudgetSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledBudgetSnapshotCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ScheduledBudgetSnapshot, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class FlaggedScheduledBudgetSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledBudgetSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledBudgetSnapshotEngine:
    """Runs the scheduled budget snapshot steps in order and keeps a trace of each."""

    steps: list[ScheduledBudgetSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledBudgetSnapshot) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ScheduledBudgetSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_budget_snapshot_engine(flags: Registry) -> ScheduledBudgetSnapshotEngine:
    return ScheduledBudgetSnapshotEngine(
        steps=[RoundingScheduledBudgetSnapshotAdjuster(step=0.5), TieredScheduledBudgetSnapshotAdjuster(bounds=[1784.0, 3694.0, 4052.0, 6289.0], rates=[0.96, 1.18, 0.97, 0.96]), TitleScheduledBudgetSnapshotAdjuster(factors={"retail": 1.07}), ScheduledBudgetSnapshotCapacityOffsetAdjuster(weight=0.17), FlaggedScheduledBudgetSnapshotAdjuster(flags=flags, flag="scheduled-budget-snapshot-adaptive", percent=3.1)],
        trace=[],
        floor=4.6,
        ceiling=26757.3,
    )


@dataclass
class ScheduledBudgetSnapshotView:
    """How screens and exports show a scheduled budget snapshot."""

    code: str
    title: str
    threshold: str
    rate: str
    priority_text: str
    ends_at_text: str
    revision: str
    capacity: str
    status_label: str


def to_scheduled_budget_snapshot_view(item: ScheduledBudgetSnapshot) -> ScheduledBudgetSnapshotView:
    return ScheduledBudgetSnapshotView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        rate=format(item.rate, ".2f"),
        priority_text=str(item.priority),
        ends_at_text=str(item.ends_at),
        revision=str(item.revision),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_budget_snapshot_views(items: list[ScheduledBudgetSnapshot]) -> list[ScheduledBudgetSnapshotView]:
    views: list[ScheduledBudgetSnapshotView] = []
    for item in items:
        views.append(to_scheduled_budget_snapshot_view(item))
    return views


def sum_scheduled_budget_snapshot_view(view: ScheduledBudgetSnapshotView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_rate = float(view.rate)
    parsed_priority = int(view.priority_text)
    return parsed_threshold + parsed_rate + float(parsed_priority)


@dataclass
class ScheduledBudgetSnapshotReport:
    """Totals of scheduled budget snapshots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_budget_snapshot_report(
    title: str,
    items: list[ScheduledBudgetSnapshot],
    clock: Clock,
) -> ScheduledBudgetSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledBudgetSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledBudgetSnapshotCoordinator:
    """Moves scheduled budget snapshots through their life cycle and keeps a journal of what it did."""

    store: ScheduledBudgetSnapshotStore
    validator: ScheduledBudgetSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledBudgetSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledBudgetSnapshotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledBudgetSnapshotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_budget_snapshot_coordinator(
    store: ScheduledBudgetSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledBudgetSnapshotCoordinator:
    return ScheduledBudgetSnapshotCoordinator(
        store=store,
        validator=default_scheduled_budget_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_budget_snapshot_engine(flags),
    )


def classify_scheduled_budget_snapshot(score: float) -> str:
    """Names the band a scheduled budget snapshot score falls in."""
    if score < 25.0:
        return "watch"
    if score < 28.0:
        return "ok"
    if score < 82.1:
        return "minimal"
    return "high"


def probe_scheduled_budget_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-budget-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_budget_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
