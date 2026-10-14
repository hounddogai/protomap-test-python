"""Access request entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AccessRequestEntryStatus(StrEnum):
    """Where a access request entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestEntry:
    """A access request entry as the access request team keeps it."""

    code: str
    label: str
    feature_name: str
    weight: float
    owner_id: str
    status: AccessRequestEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestEntryStatus) -> bool:
        match self.status:
            case AccessRequestEntryStatus.PLANNED:
                match next_:
                    case AccessRequestEntryStatus.CANCELLED:
                        return True
                return False
            case AccessRequestEntryStatus.SCHEDULED:
                match next_:
                    case AccessRequestEntryStatus.COMPLETED | AccessRequestEntryStatus.CANCELLED:
                        return True
                return False
            case AccessRequestEntryStatus.IN_PROGRESS:
                match next_:
                    case AccessRequestEntryStatus.COMPLETED:
                        return True
                return False
            case AccessRequestEntryStatus.COMPLETED:
                return next_ == AccessRequestEntryStatus.CANCELLED
        return False

    def move_to(self, next_: AccessRequestEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'access request entry'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> AccessRequestEntry:
        return AccessRequestEntry(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            weight=self.weight,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_entry(code: str, label: str) -> AccessRequestEntry:
    """Starts a access request entry in status planned."""
    return AccessRequestEntry(
        code=code,
        label=label,
        feature_name="",
        weight=0.0,
        owner_id="",
        status=AccessRequestEntryStatus.PLANNED,
    )


class AccessRequestEntryRule(Protocol):
    """A rule a access request entry must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestEntry) -> list[str]: ...


@dataclass
class AccessRequestEntryFeatureNameLengthRule:
    max_length: int

    def check(self, item: AccessRequestEntry) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestEntryRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestEntryWeightRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestEntry) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestEntryValidator:
    """Runs every rule of a access request entry."""

    rules: list[AccessRequestEntryRule]

    def validate(self, item: AccessRequestEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_entry_validator() -> AccessRequestEntryValidator:
    return AccessRequestEntryValidator(
        rules=[AccessRequestEntryFeatureNameLengthRule(max_length=86400), AccessRequestEntryRequiredLabelRule(message="access request entry needs an entry"), AccessRequestEntryWeightRangeRule(min=3.7, max=4602.2)],
    )


class AccessRequestEntryStore(Protocol):
    """Keeps access request entries by code."""

    def find(self, code: str) -> AccessRequestEntry | None: ...

    def save(self, item: AccessRequestEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestEntry]: ...


@dataclass
class MemoryAccessRequestEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestEntry]
    order: list[str]

    def find(self, code: str) -> AccessRequestEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestEntry) -> None:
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

    def list(self) -> list[AccessRequestEntry]:
        out: list[AccessRequestEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_entry_store() -> AccessRequestEntryStore:
    return MemoryAccessRequestEntryStore(items={}, order=[])


@dataclass
class CachedAccessRequestEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestEntryStore
    entries: dict[str, AccessRequestEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestEntry]:
        return self.inner.list()


def new_cached_access_request_entry_store(
    inner: MemoryAccessRequestEntryStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestEntryStore:
    return CachedAccessRequestEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestEntryQuery:
    """Selects access request entries. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestEntry]) -> list[AccessRequestEntry]:
        matched: list[AccessRequestEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_entries(
    store: AccessRequestEntryStore,
    query: AccessRequestEntryQuery,
) -> list[AccessRequestEntry]:
    return query.apply(store.list())


class AccessRequestEntryStep(Protocol):
    """One step of the access request entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestEntry, value: float) -> float: ...


@dataclass
class MinimumAccessRequestEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAccessRequestEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAccessRequestEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAccessRequestEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AccessRequestEntryEngine:
    """Runs the access request entry steps in order and keeps a trace of each."""

    steps: list[AccessRequestEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AccessRequestEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_access_request_entry_engine() -> AccessRequestEntryEngine:
    return AccessRequestEntryEngine(
        steps=[MinimumAccessRequestEntryAdjuster(minimum=31.2), CapAccessRequestEntryAdjuster(cap=3575.0), PercentAccessRequestEntryAdjuster(percent=3.6), RoundingAccessRequestEntryAdjuster(step=5.0)],
        trace=[],
        floor=2.8,
        ceiling=55003.4,
    )


@dataclass
class AccessRequestEntryService:
    """Moves access request entries through their life cycle and keeps a journal of what it did."""

    store: AccessRequestEntryStore
    validator: AccessRequestEntryValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request entry {code} not found")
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


def new_access_request_entry_service(store: AccessRequestEntryStore, clock: Clock) -> AccessRequestEntryService:
    return AccessRequestEntryService(
        store=store,
        validator=default_access_request_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_entry_engine(),
    )


def probe_access_request_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_access_request_entry(score: float) -> str:
    """Names the band a access request entry score falls in."""
    if score < 28.9:
        return "low"
    if score < 72.3:
        return "medium"
    if score < 78.1:
        return "critical"
    if score < 96.4:
        return "minimal"
    return "high"


def merge_access_request_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
