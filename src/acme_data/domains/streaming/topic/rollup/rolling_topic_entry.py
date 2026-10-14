"""Rolling topic entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingTopicEntryStatus(StrEnum):
    """Where a rolling topic entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingTopicEntry:
    """A rolling topic entry. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    drift: float
    freshness_hours: int
    notes: str
    threshold: float
    status: RollingTopicEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingTopicEntryStatus) -> bool:
        match self.status:
            case RollingTopicEntryStatus.OPEN:
                return next_ == RollingTopicEntryStatus.IN_REVIEW or next_ == RollingTopicEntryStatus.REOPENED
            case RollingTopicEntryStatus.IN_REVIEW:
                match next_:
                    case RollingTopicEntryStatus.ARCHIVED:
                        return True
                return False
            case RollingTopicEntryStatus.RESOLVED:
                match next_:
                    case RollingTopicEntryStatus.REOPENED | RollingTopicEntryStatus.ARCHIVED:
                        return True
                return False
            case RollingTopicEntryStatus.REOPENED:
                match next_:
                    case RollingTopicEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTopicEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling topic entry'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) - self.drift, 2)

    def copy(self) -> RollingTopicEntry:
        return RollingTopicEntry(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_topic_entry(code: str, label: str) -> RollingTopicEntry:
    """Starts a rolling topic entry in status open."""
    return RollingTopicEntry(
        code=code,
        label=label,
        batch_size=0,
        drift=0.0,
        freshness_hours=0,
        notes="",
        threshold=0.0,
        status=RollingTopicEntryStatus.OPEN,
    )


class RollingTopicEntryRule(Protocol):
    """A rule a rolling topic entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicEntry) -> list[str]: ...


@dataclass
class RollingTopicEntryRequiredCodeRule:
    message: str

    def check(self, item: RollingTopicEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicEntryFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RollingTopicEntry) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTopicEntryLabelLengthRule:
    max_length: int

    def check(self, item: RollingTopicEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicEntryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollingTopicEntry) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTopicEntryCodeLengthRule:
    max_length: int

    def check(self, item: RollingTopicEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicEntryNotesLengthRule:
    max_length: int

    def check(self, item: RollingTopicEntry) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicEntryValidator:
    """Runs every rule of a rolling topic entry."""

    rules: list[RollingTopicEntryRule]

    def validate(self, item: RollingTopicEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTopicEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_entry_validator() -> RollingTopicEntryValidator:
    return RollingTopicEntryValidator(
        rules=[RollingTopicEntryRequiredCodeRule(message="rolling topic entry needs a value"), RollingTopicEntryFreshnessHoursRangeRule(min=120, max=255), RollingTopicEntryLabelLengthRule(max_length=32), RollingTopicEntryBatchSizeRangeRule(min=32, max=64), RollingTopicEntryCodeLengthRule(max_length=3600), RollingTopicEntryNotesLengthRule(max_length=120)],
    )


class RollingTopicEntryStore(Protocol):
    """Keeps rolling topic entries by code."""

    def find(self, code: str) -> RollingTopicEntry | None: ...

    def save(self, item: RollingTopicEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTopicEntry]: ...


@dataclass
class MemoryRollingTopicEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTopicEntry]
    order: list[str]

    def find(self, code: str) -> RollingTopicEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTopicEntry) -> None:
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

    def list(self) -> list[RollingTopicEntry]:
        out: list[RollingTopicEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_topic_entry_store() -> RollingTopicEntryStore:
    return MemoryRollingTopicEntryStore(items={}, order=[])


@dataclass
class CachedRollingTopicEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTopicEntryStore
    entries: dict[str, RollingTopicEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTopicEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTopicEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTopicEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTopicEntry]:
        return self.inner.list()


def new_cached_rolling_topic_entry_store(
    inner: MemoryRollingTopicEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingTopicEntryStore:
    return CachedRollingTopicEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingTopicEntryQuery:
    """Selects rolling topic entries. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTopicEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTopicEntry]) -> list[RollingTopicEntry]:
        matched: list[RollingTopicEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_topic_entries(
    store: RollingTopicEntryStore,
    query: RollingTopicEntryQuery,
) -> list[RollingTopicEntry]:
    return query.apply(store.list())


class RollingTopicEntryStep(Protocol):
    """One step of the rolling topic entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTopicEntry, value: float) -> float: ...


@dataclass
class RollingTopicEntryThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RollingTopicEntry, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class LabelRollingTopicEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingTopicEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingTopicEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTopicEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingTopicEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTopicEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingTopicEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingTopicEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingTopicEntryEngine:
    """Runs the rolling topic entry steps in order and keeps a trace of each."""

    steps: list[RollingTopicEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingTopicEntry) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[RollingTopicEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_topic_entry_engine(flags: Registry) -> RollingTopicEntryEngine:
    return RollingTopicEntryEngine(
        steps=[RollingTopicEntryThresholdOffsetAdjuster(weight=0.29), LabelRollingTopicEntryAdjuster(factors={"west": 1.04, "online": 1.07}), FlaggedRollingTopicEntryAdjuster(flags=flags, flag="rolling-topic-entry-pending", percent=-9.4), TieredRollingTopicEntryAdjuster(bounds=[9198.0, 9775.0], rates=[0.89, 0.84]), RoundingRollingTopicEntryAdjuster(step=5.0)],
        trace=[],
        floor=4.8,
        ceiling=32390.8,
    )


@dataclass
class RollingTopicEntryService:
    """Moves rolling topic entries through their life cycle and keeps a journal of what it did."""

    store: RollingTopicEntryStore
    validator: RollingTopicEntryValidator
    clock: Clock
    journal: list[str]
    engine: RollingTopicEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTopicEntryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTopicEntryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic entry {code} not found")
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


def new_rolling_topic_entry_service(
    store: RollingTopicEntryStore,
    clock: Clock,
    flags: Registry,
) -> RollingTopicEntryService:
    return RollingTopicEntryService(
        store=store,
        validator=default_rolling_topic_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_topic_entry_engine(flags),
    )


def rolling_topic_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91931.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91931.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_topic_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_rolling_topic_entry(score: float) -> str:
    """Names the band a rolling topic entry score falls in."""
    if score < 58.5:
        return "watch"
    if score < 75.8:
        return "low"
    return "ok"
