"""Replay entries: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayEntryStatus(StrEnum):
    """Where a replay entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ReplayEntry:
    """A replay entry. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    locale: str
    checksum: str
    limit: int
    timezone: str
    priority: int
    rate: float
    duration_minutes: int
    status: ReplayEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ReplayEntryStatus) -> bool:
        match self.status:
            case ReplayEntryStatus.IDLE:
                match next_:
                    case ReplayEntryStatus.WARMING | ReplayEntryStatus.DRAINING:
                        return True
                return False
            case ReplayEntryStatus.WARMING:
                return next_ == ReplayEntryStatus.READY
            case ReplayEntryStatus.READY:
                return next_ == ReplayEntryStatus.DRAINING
            case ReplayEntryStatus.DRAINING:
                match next_:
                    case ReplayEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.priority) * float(self.duration_minutes), 2)

    def copy(self) -> ReplayEntry:
        return ReplayEntry(
            code=self.code,
            label=self.label,
            category=self.category,
            locale=self.locale,
            checksum=self.checksum,
            limit=self.limit,
            timezone=self.timezone,
            priority=self.priority,
            rate=self.rate,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_replay_entry(code: str, label: str) -> ReplayEntry:
    """Starts a replay entry in status idle."""
    return ReplayEntry(
        code=code,
        label=label,
        category="",
        locale="",
        checksum="",
        limit=0,
        timezone="",
        priority=0,
        rate=0.0,
        duration_minutes=0,
        status=ReplayEntryStatus.IDLE,
    )


class ReplayEntryRule(Protocol):
    """A rule a replay entry must pass. Check returns its problems, or none."""

    def check(self, item: ReplayEntry) -> list[str]: ...


@dataclass
class ReplayEntryLabelLengthRule:
    max_length: int

    def check(self, item: ReplayEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayEntryRequiredLocaleRule:
    message: str

    def check(self, item: ReplayEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayEntryLimitRangeRule:
    min: int
    max: int

    def check(self, item: ReplayEntry) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayEntryRequiredCategoryRule:
    message: str

    def check(self, item: ReplayEntry) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayEntryValidator:
    """Runs every rule of a replay entry."""

    rules: list[ReplayEntryRule]

    def validate(self, item: ReplayEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_entry_validator() -> ReplayEntryValidator:
    return ReplayEntryValidator(
        rules=[ReplayEntryLabelLengthRule(max_length=255), ReplayEntryRequiredLocaleRule(message="replay entry needs this field"), ReplayEntryLimitRangeRule(min=120, max=86400), ReplayEntryRequiredCategoryRule(message="replay entry needs this field")],
    )


class ReplayEntryStore(Protocol):
    """Keeps replay entries by code."""

    def find(self, code: str) -> ReplayEntry | None: ...

    def save(self, item: ReplayEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayEntry]: ...


@dataclass
class MemoryReplayEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayEntry]
    order: list[str]

    def find(self, code: str) -> ReplayEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayEntry) -> None:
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

    def list(self) -> list[ReplayEntry]:
        out: list[ReplayEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_entry_store() -> ReplayEntryStore:
    return MemoryReplayEntryStore(items={}, order=[])


@dataclass
class CachedReplayEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayEntryStore
    entries: dict[str, ReplayEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayEntry]:
        return self.inner.list()


def new_cached_replay_entry_store(inner: MemoryReplayEntryStore, ttl: int, clock: Clock) -> ReplayEntryStore:
    return CachedReplayEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayEntryQuery:
    """Selects replay entries. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayEntry]) -> list[ReplayEntry]:
        matched: list[ReplayEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_entries(store: ReplayEntryStore, query: ReplayEntryQuery) -> list[ReplayEntry]:
    return query.apply(store.list())


class ReplayEntryStep(Protocol):
    """One step of the replay entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayEntry, value: float) -> float: ...


@dataclass
class TieredReplayEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentReplayEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryReplayEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ReplayEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedReplayEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayEntryDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ReplayEntry, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class ReplayEntryEngine:
    """Runs the replay entry steps in order and keeps a trace of each."""

    steps: list[ReplayEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ReplayEntry) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ReplayEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_replay_entry_engine(flags: Registry) -> ReplayEntryEngine:
    return ReplayEntryEngine(
        steps=[TieredReplayEntryAdjuster(bounds=[1368.0, 4810.0, 8640.0], rates=[1.07, 0.81, 1.16]), PercentReplayEntryAdjuster(percent=14.5), CategoryReplayEntryAdjuster(factors={"central": 0.72, "east": 0.76, "north": 0.73}), FlaggedReplayEntryAdjuster(flags=flags, flag="replay-entry-tiered", percent=-4.1), ReplayEntryDurationMinutesOffsetAdjuster(weight=0.02)],
        trace=[],
        floor=4.4,
        ceiling=73693.1,
    )


@dataclass
class ReplayEntryReport:
    """Totals of replay entries by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_replay_entry_report(title: str, items: list[ReplayEntry], clock: Clock) -> ReplayEntryReport:
    groups: dict[str, list[ReplayEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ReplayEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayEntryManager:
    """Moves replay entries through their life cycle and keeps a journal of what it did."""

    store: ReplayEntryStore
    validator: ReplayEntryValidator
    clock: Clock
    journal: list[str]
    engine: ReplayEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay entry {code} not found")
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


def new_replay_entry_manager(store: ReplayEntryStore, clock: Clock, flags: Registry) -> ReplayEntryManager:
    return ReplayEntryManager(
        store=store,
        validator=default_replay_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_entry_engine(flags),
    )


def replay_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65802.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65802.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_replay_entry_code(code: str) -> str:
    """Puts a replay entry code in its canonical RE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RE-"):
        return clean
    return f"RE-{clean.replace(' ', '-')}"
