"""Scheduled parameter entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledParameterEntryStatus(StrEnum):
    """Where a scheduled parameter entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledParameterEntry:
    """A scheduled parameter entry as the parameter team keeps it."""

    code: str
    title: str
    ratio: float
    name: str
    timezone: str
    phone: str
    region: str
    sample_rate: float
    owner_team: str
    window_days: int
    active: bool
    status: ScheduledParameterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledParameterEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledParameterEntryStatus) -> bool:
        match self.status:
            case ScheduledParameterEntryStatus.PLANNED:
                match next_:
                    case ScheduledParameterEntryStatus.SCHEDULED | ScheduledParameterEntryStatus.COMPLETED:
                        return True
                return False
            case ScheduledParameterEntryStatus.SCHEDULED:
                return next_ == ScheduledParameterEntryStatus.COMPLETED
            case ScheduledParameterEntryStatus.IN_PROGRESS:
                return next_ == ScheduledParameterEntryStatus.COMPLETED or next_ == ScheduledParameterEntryStatus.CANCELLED
            case ScheduledParameterEntryStatus.COMPLETED:
                match next_:
                    case ScheduledParameterEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledParameterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled parameter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(self.sample_rate + self.ratio, 2)

    def copy(self) -> ScheduledParameterEntry:
        return ScheduledParameterEntry(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            name=self.name,
            timezone=self.timezone,
            phone=self.phone,
            region=self.region,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            window_days=self.window_days,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_parameter_entry(code: str, title: str) -> ScheduledParameterEntry:
    """Starts a scheduled parameter entry in status planned."""
    return ScheduledParameterEntry(
        code=code,
        title=title,
        ratio=0.0,
        name="",
        timezone="",
        phone="",
        region="",
        sample_rate=0.0,
        owner_team="",
        window_days=0,
        active=False,
        status=ScheduledParameterEntryStatus.PLANNED,
    )


class ScheduledParameterEntryRule(Protocol):
    """A rule a scheduled parameter entry must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledParameterEntry) -> list[str]: ...


@dataclass
class ScheduledParameterEntryRequiredTitleRule:
    message: str

    def check(self, item: ScheduledParameterEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledParameterEntryRequiredCodeRule:
    message: str

    def check(self, item: ScheduledParameterEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledParameterEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledParameterEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ScheduledParameterEntryValidator:
    """Runs every rule of a scheduled parameter entry."""

    rules: list[ScheduledParameterEntryRule]

    def validate(self, item: ScheduledParameterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledParameterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledParameterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_parameter_entry_validator() -> ScheduledParameterEntryValidator:
    return ScheduledParameterEntryValidator(
        rules=[ScheduledParameterEntryRequiredTitleRule(message="scheduled parameter entry needs this field"), ScheduledParameterEntryRequiredCodeRule(message="scheduled parameter entry needs this field"), ScheduledParameterEntryAllowedCodeRule(allowed=[])],
    )


class ScheduledParameterEntryStore(Protocol):
    """Keeps scheduled parameter entries by code."""

    def find(self, code: str) -> ScheduledParameterEntry | None: ...

    def save(self, item: ScheduledParameterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledParameterEntry]: ...


@dataclass
class MemoryScheduledParameterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledParameterEntry]
    order: list[str]

    def find(self, code: str) -> ScheduledParameterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledParameterEntry) -> None:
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

    def list(self) -> list[ScheduledParameterEntry]:
        out: list[ScheduledParameterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_parameter_entry_store() -> ScheduledParameterEntryStore:
    return MemoryScheduledParameterEntryStore(items={}, order=[])


@dataclass
class CachedScheduledParameterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledParameterEntryStore
    entries: dict[str, ScheduledParameterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledParameterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledParameterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledParameterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledParameterEntry]:
        return self.inner.list()


def new_cached_scheduled_parameter_entry_store(
    inner: MemoryScheduledParameterEntryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledParameterEntryStore:
    return CachedScheduledParameterEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledParameterEntryQuery:
    """Selects scheduled parameter entries. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledParameterEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledParameterEntry]) -> list[ScheduledParameterEntry]:
        matched: list[ScheduledParameterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_parameter_entries(
    store: ScheduledParameterEntryStore,
    query: ScheduledParameterEntryQuery,
) -> list[ScheduledParameterEntry]:
    return query.apply(store.list())


class ScheduledParameterEntryModifier(Protocol):
    """One step of the scheduled parameter entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledParameterEntry, value: float) -> float: ...


@dataclass
class PercentScheduledParameterEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledParameterEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionScheduledParameterEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ScheduledParameterEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledParameterEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledParameterEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledParameterEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledParameterEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledParameterEntryEngine:
    """Runs the scheduled parameter entry steps in order and keeps a trace of each."""

    steps: list[ScheduledParameterEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledParameterEntry) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledParameterEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_parameter_entry_engine() -> ScheduledParameterEntryEngine:
    return ScheduledParameterEntryEngine(
        steps=[PercentScheduledParameterEntryAdjuster(percent=23.1), RegionScheduledParameterEntryAdjuster(factors={"online": 0.72, "east": 1.17, "south": 1.01}), TieredScheduledParameterEntryAdjuster(bounds=[6171.0, 6321.0], rates=[1.11, 0.83]), CapScheduledParameterEntryAdjuster(cap=10649.0)],
        trace=[],
        floor=2.8,
        ceiling=72565.4,
    )


@dataclass
class ScheduledParameterEntryDesk:
    """Moves scheduled parameter entries through their life cycle and keeps a journal of what it did."""

    store: ScheduledParameterEntryStore
    validator: ScheduledParameterEntryValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledParameterEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled parameter entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledParameterEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled parameter entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledParameterEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled parameter entry {code} not found")
        result = self.engine.price(item)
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


def new_scheduled_parameter_entry_desk(
    store: ScheduledParameterEntryStore,
    clock: Clock,
) -> ScheduledParameterEntryDesk:
    return ScheduledParameterEntryDesk(
        store=store,
        validator=default_scheduled_parameter_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_parameter_entry_engine(),
    )


def probe_scheduled_parameter_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-parameter-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_scheduled_parameter_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
