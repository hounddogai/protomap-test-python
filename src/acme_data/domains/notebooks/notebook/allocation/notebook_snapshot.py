"""Notebook snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.ledger.schedule_cycle import ScheduleCycle, schedule_cycle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookSnapshotStatus(StrEnum):
    """Where a notebook snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookSnapshot:
    """A notebook snapshot as the notebook team keeps it."""

    code: str
    title: str
    window_days: int
    channel: str
    accuracy: float
    currency: str
    duration_minutes: int
    capacity: int
    priority: int
    partition: str
    status: NotebookSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookSnapshotStatus) -> bool:
        match self.status:
            case NotebookSnapshotStatus.OPEN:
                return next_ == NotebookSnapshotStatus.RESOLVED or next_ == NotebookSnapshotStatus.REOPENED
            case NotebookSnapshotStatus.IN_REVIEW:
                return next_ == NotebookSnapshotStatus.REOPENED
            case NotebookSnapshotStatus.RESOLVED:
                match next_:
                    case NotebookSnapshotStatus.REOPENED:
                        return True
                return False
            case NotebookSnapshotStatus.REOPENED:
                match next_:
                    case NotebookSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'notebook snapshot'} {self.code}"

    def effective_value(self) -> float:
        return round(self.accuracy * float(self.priority), 2)

    def copy(self) -> NotebookSnapshot:
        return NotebookSnapshot(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            channel=self.channel,
            accuracy=self.accuracy,
            currency=self.currency,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            priority=self.priority,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_notebook_snapshot(code: str, title: str) -> NotebookSnapshot:
    """Starts a notebook snapshot in status open."""
    return NotebookSnapshot(
        code=code,
        title=title,
        window_days=0,
        channel="",
        accuracy=0.0,
        currency="",
        duration_minutes=0,
        capacity=0,
        priority=0,
        partition="",
        status=NotebookSnapshotStatus.OPEN,
    )


class NotebookSnapshotRule(Protocol):
    """A rule a notebook snapshot must pass. Check returns its problems, or none."""

    def check(self, item: NotebookSnapshot) -> list[str]: ...


@dataclass
class NotebookSnapshotCurrencyLengthRule:
    max_length: int

    def check(self, item: NotebookSnapshot) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookSnapshotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: NotebookSnapshot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookSnapshotAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: NotebookSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is stale"]
        return []


@dataclass
class NotebookSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: NotebookSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookSnapshotRequiredCurrencyRule:
    message: str

    def check(self, item: NotebookSnapshot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: NotebookSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookSnapshotValidator:
    """Runs every rule of a notebook snapshot."""

    rules: list[NotebookSnapshotRule]

    def validate(self, item: NotebookSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_snapshot_validator() -> NotebookSnapshotValidator:
    return NotebookSnapshotValidator(
        rules=[NotebookSnapshotCurrencyLengthRule(max_length=16), NotebookSnapshotDurationMinutesRangeRule(min=64, max=1000), NotebookSnapshotAllowedCurrencyRule(allowed=["primary"]), NotebookSnapshotTitleLengthRule(max_length=80), NotebookSnapshotRequiredCurrencyRule(message="notebook snapshot needs an entry"), NotebookSnapshotCodeLengthRule(max_length=86400)],
    )


class NotebookSnapshotStore(Protocol):
    """Keeps notebook snapshots by code."""

    def find(self, code: str) -> NotebookSnapshot | None: ...

    def save(self, item: NotebookSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookSnapshot]: ...


@dataclass
class MemoryNotebookSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookSnapshot]
    order: list[str]

    def find(self, code: str) -> NotebookSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookSnapshot) -> None:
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

    def list(self) -> list[NotebookSnapshot]:
        out: list[NotebookSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_snapshot_store() -> NotebookSnapshotStore:
    return MemoryNotebookSnapshotStore(items={}, order=[])


@dataclass
class CachedNotebookSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookSnapshotStore
    entries: dict[str, NotebookSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookSnapshot]:
        return self.inner.list()


def new_cached_notebook_snapshot_store(
    inner: MemoryNotebookSnapshotStore,
    ttl: int,
    clock: Clock,
) -> NotebookSnapshotStore:
    return CachedNotebookSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookSnapshotQuery:
    """Selects notebook snapshots. Empty fields match all."""

    channel: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookSnapshot]) -> list[NotebookSnapshot]:
        matched: list[NotebookSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_snapshots(store: NotebookSnapshotStore, query: NotebookSnapshotQuery) -> list[NotebookSnapshot]:
    return query.apply(store.list())


class NotebookSnapshotAdjuster(Protocol):
    """One step of the notebook snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookSnapshot, value: float) -> float: ...


@dataclass
class NotebookSnapshotDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: NotebookSnapshot, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class FlaggedNotebookSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapNotebookSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentNotebookSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumNotebookSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NotebookSnapshotEngine:
    """Runs the notebook snapshot steps in order and keeps a trace of each."""

    steps: list[NotebookSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookSnapshot) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_snapshot_engine(flags: Registry) -> NotebookSnapshotEngine:
    return NotebookSnapshotEngine(
        steps=[NotebookSnapshotDurationMinutesOffsetAdjuster(weight=0.79), FlaggedNotebookSnapshotAdjuster(flags=flags, flag="notebook-snapshot-tiered", percent=2.9), TieredNotebookSnapshotAdjuster(bounds=[2694.0, 7704.0, 8264.0, 8957.0], rates=[1.04, 0.84, 1.03, 0.94]), CapNotebookSnapshotAdjuster(cap=1469.0), PercentNotebookSnapshotAdjuster(percent=1.2), MinimumNotebookSnapshotAdjuster(minimum=6.3)],
        trace=[],
        floor=0.4,
        ceiling=70501.2,
    )


@dataclass
class NotebookSnapshotView:
    """How screens and exports show a notebook snapshot."""

    code: str
    title_text: str
    window_days_text: str
    channel: str
    accuracy: str
    currency_text: str
    duration_minutes_text: str
    capacity_text: str
    priority: str
    partition: str
    status_label: str


def to_notebook_snapshot_view(item: NotebookSnapshot) -> NotebookSnapshotView:
    return NotebookSnapshotView(
        code=truncate(item.code, 120),
        title_text=truncate(item.title, 120),
        window_days_text=str(item.window_days),
        channel=item.channel,
        accuracy=format(item.accuracy, ".2f"),
        currency_text=truncate(item.currency, 64),
        duration_minutes_text=str(item.duration_minutes),
        capacity_text=str(item.capacity),
        priority=str(item.priority),
        partition=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_snapshot_views(items: list[NotebookSnapshot]) -> list[NotebookSnapshotView]:
    views: list[NotebookSnapshotView] = []
    for item in items:
        views.append(to_notebook_snapshot_view(item))
    return views


def sum_notebook_snapshot_view(view: NotebookSnapshotView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_window_days) + parsed_accuracy + float(parsed_duration_minutes)


@dataclass
class NotebookSnapshotReport:
    """Totals of notebook snapshots by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_notebook_snapshot_report(
    title: str,
    items: list[NotebookSnapshot],
    clock: Clock,
) -> NotebookSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return NotebookSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookSnapshotWorkflow:
    """Moves notebook snapshots through their life cycle and keeps a journal of what it did."""

    store: NotebookSnapshotStore
    validator: NotebookSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: NotebookSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook snapshot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_notebook_snapshot_workflow(
    store: NotebookSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> NotebookSnapshotWorkflow:
    return NotebookSnapshotWorkflow(
        store=store,
        validator=default_notebook_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_snapshot_engine(flags),
    )


def probe_notebook_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_notebook_snapshot_code(code: str) -> str:
    """Puts a notebook snapshot code in its canonical NS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NS-"):
        return clean
    return f"NS-{clean.replace(' ', '-')}"


def summarize_schedule_cycles_for_snapshot(items: list[ScheduleCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_notebook_snapshots_from_cycle(items: list[ScheduleCycle]) -> list[NotebookSnapshot]:
    out: list[NotebookSnapshot] = []
    for item in items:
        derived = new_notebook_snapshot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_notebook_snapshot(item: NotebookSnapshot) -> str:
    return schedule_cycle_bucket(item.effective_value())
