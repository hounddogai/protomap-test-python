"""Throttle entries: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleEntryStatus(StrEnum):
    """Where a throttle entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ThrottleEntry:
    """A throttle entry. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    approved: bool
    notes: str
    title: str
    ends_at: int
    status: ThrottleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ThrottleEntryStatus) -> bool:
        match self.status:
            case ThrottleEntryStatus.IDLE:
                match next_:
                    case ThrottleEntryStatus.DRAINING:
                        return True
                return False
            case ThrottleEntryStatus.WARMING:
                return next_ == ThrottleEntryStatus.DRAINING
            case ThrottleEntryStatus.READY:
                return next_ == ThrottleEntryStatus.DRAINING
            case ThrottleEntryStatus.DRAINING:
                return next_ == ThrottleEntryStatus.STOPPED
        return False

    def move_to(self, next_: ThrottleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.created_at) - float(self.ends_at), 2)

    def copy(self) -> ThrottleEntry:
        return ThrottleEntry(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            approved=self.approved,
            notes=self.notes,
            title=self.title,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_entry(code: str, name: str) -> ThrottleEntry:
    """Starts a throttle entry in status idle."""
    return ThrottleEntry(
        code=code,
        name=name,
        created_at=0,
        approved=False,
        notes="",
        title="",
        ends_at=0,
        status=ThrottleEntryStatus.IDLE,
    )


class ThrottleEntryRule(Protocol):
    """A rule a throttle entry must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleEntry) -> list[str]: ...


@dataclass
class ThrottleEntryAllowedNameRule:
    allowed: list[str]

    def check(self, item: ThrottleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class ThrottleEntryRequiredCodeRule:
    message: str

    def check(self, item: ThrottleEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleEntryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleEntry) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ThrottleEntryRequiredNameRule:
    message: str

    def check(self, item: ThrottleEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleEntryRequiredNotesRule:
    message: str

    def check(self, item: ThrottleEntry) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleEntryValidator:
    """Runs every rule of a throttle entry."""

    rules: list[ThrottleEntryRule]

    def validate(self, item: ThrottleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_entry_validator() -> ThrottleEntryValidator:
    return ThrottleEntryValidator(
        rules=[ThrottleEntryAllowedNameRule(allowed=["pending"]), ThrottleEntryRequiredCodeRule(message="throttle entry needs this field"), ThrottleEntryEndsAtRangeRule(min=64, max=120), ThrottleEntryRequiredNameRule(message="throttle entry needs a value"), ThrottleEntryRequiredNotesRule(message="throttle entry needs this field")],
    )


class ThrottleEntryStore(Protocol):
    """Keeps throttle entries by code."""

    def find(self, code: str) -> ThrottleEntry | None: ...

    def save(self, item: ThrottleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleEntry]: ...


@dataclass
class MemoryThrottleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleEntry]
    order: list[str]

    def find(self, code: str) -> ThrottleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleEntry) -> None:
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

    def list(self) -> list[ThrottleEntry]:
        out: list[ThrottleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_entry_store() -> ThrottleEntryStore:
    return MemoryThrottleEntryStore(items={}, order=[])


@dataclass
class CachedThrottleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleEntryStore
    entries: dict[str, ThrottleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleEntry]:
        return self.inner.list()


def new_cached_throttle_entry_store(inner: MemoryThrottleEntryStore, ttl: int, clock: Clock) -> ThrottleEntryStore:
    return CachedThrottleEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleEntryQuery:
    """Selects throttle entries. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleEntry]) -> list[ThrottleEntry]:
        matched: list[ThrottleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_entries(store: ThrottleEntryStore, query: ThrottleEntryQuery) -> list[ThrottleEntry]:
    return query.apply(store.list())


class ThrottleEntryAdjuster(Protocol):
    """One step of the throttle entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleEntry, value: float) -> float: ...


@dataclass
class CapThrottleEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingThrottleEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedThrottleEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleEntryEngine:
    """Runs the throttle entry steps in order and keeps a trace of each."""

    steps: list[ThrottleEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleEntry) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_entry_engine(flags: Registry) -> ThrottleEntryEngine:
    return ThrottleEntryEngine(
        steps=[CapThrottleEntryAdjuster(cap=48007.0), RoundingThrottleEntryAdjuster(step=0.25), FlaggedThrottleEntryAdjuster(flags=flags, flag="throttle-entry-primary", percent=6.4)],
        trace=[],
        floor=1.3,
        ceiling=35998.1,
    )


@dataclass
class ThrottleEntryReport:
    """Totals of throttle entries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_throttle_entry_report(title: str, items: list[ThrottleEntry], clock: Clock) -> ThrottleEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleEntryManager:
    """Moves throttle entries through their life cycle and keeps a journal of what it did."""

    store: ThrottleEntryStore
    validator: ThrottleEntryValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_throttle_entry_manager(store: ThrottleEntryStore, clock: Clock, flags: Registry) -> ThrottleEntryManager:
    return ThrottleEntryManager(
        store=store,
        validator=default_throttle_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_entry_engine(flags),
    )


def normalize_throttle_entry_code(code: str) -> str:
    """Puts a throttle entry code in its canonical TE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TE-"):
        return clean
    return f"TE-{clean.replace(' ', '-')}"


def probe_throttle_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
