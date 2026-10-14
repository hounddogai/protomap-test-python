"""Legacy access request preferences: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyAccessRequestPreferenceStatus(StrEnum):
    """Where a legacy access request preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyAccessRequestPreference:
    """A legacy access request preference. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    sequence: int
    active: bool
    attempts: int
    approved: bool
    status: LegacyAccessRequestPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAccessRequestPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyAccessRequestPreferenceStatus) -> bool:
        match self.status:
            case LegacyAccessRequestPreferenceStatus.NEW:
                return next_ == LegacyAccessRequestPreferenceStatus.RUNNING or next_ == LegacyAccessRequestPreferenceStatus.FAILED
            case LegacyAccessRequestPreferenceStatus.QUEUED:
                match next_:
                    case LegacyAccessRequestPreferenceStatus.RUNNING:
                        return True
                return False
            case LegacyAccessRequestPreferenceStatus.RUNNING:
                return next_ == LegacyAccessRequestPreferenceStatus.DONE or next_ == LegacyAccessRequestPreferenceStatus.FAILED
            case LegacyAccessRequestPreferenceStatus.DONE:
                match next_:
                    case LegacyAccessRequestPreferenceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAccessRequestPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy access request preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy access request preference'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.attempts) + float(self.capacity), 2)

    def copy(self) -> LegacyAccessRequestPreference:
        return LegacyAccessRequestPreference(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            sequence=self.sequence,
            active=self.active,
            attempts=self.attempts,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_access_request_preference(code: str, name: str) -> LegacyAccessRequestPreference:
    """Starts a legacy access request preference in status new."""
    return LegacyAccessRequestPreference(
        code=code,
        name=name,
        capacity=0,
        sequence=0,
        active=False,
        attempts=0,
        approved=False,
        status=LegacyAccessRequestPreferenceStatus.NEW,
    )


class LegacyAccessRequestPreferenceRule(Protocol):
    """A rule a legacy access request preference must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAccessRequestPreference) -> list[str]: ...


@dataclass
class LegacyAccessRequestPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: LegacyAccessRequestPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyAccessRequestPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAccessRequestPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAccessRequestPreferenceRequiredNameRule:
    message: str

    def check(self, item: LegacyAccessRequestPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAccessRequestPreferenceNameLengthRule:
    max_length: int

    def check(self, item: LegacyAccessRequestPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAccessRequestPreferenceSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAccessRequestPreference) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyAccessRequestPreferenceAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAccessRequestPreference) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LegacyAccessRequestPreferenceValidator:
    """Runs every rule of a legacy access request preference."""

    rules: list[LegacyAccessRequestPreferenceRule]

    def validate(self, item: LegacyAccessRequestPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAccessRequestPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAccessRequestPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_access_request_preference_validator() -> LegacyAccessRequestPreferenceValidator:
    return LegacyAccessRequestPreferenceValidator(
        rules=[LegacyAccessRequestPreferenceCodePrefixRule(prefix="X"), LegacyAccessRequestPreferenceCodeLengthRule(max_length=64), LegacyAccessRequestPreferenceRequiredNameRule(message="legacy access request preference needs a value"), LegacyAccessRequestPreferenceNameLengthRule(max_length=86400), LegacyAccessRequestPreferenceSequenceRangeRule(min=64, max=3600), LegacyAccessRequestPreferenceAttemptsRangeRule(min=120, max=1000)],
    )


class LegacyAccessRequestPreferenceStore(Protocol):
    """Keeps legacy access request preferences by code."""

    def find(self, code: str) -> LegacyAccessRequestPreference | None: ...

    def save(self, item: LegacyAccessRequestPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAccessRequestPreference]: ...


@dataclass
class MemoryLegacyAccessRequestPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAccessRequestPreference]
    order: list[str]

    def find(self, code: str) -> LegacyAccessRequestPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAccessRequestPreference) -> None:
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

    def list(self) -> list[LegacyAccessRequestPreference]:
        out: list[LegacyAccessRequestPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_access_request_preference_store() -> LegacyAccessRequestPreferenceStore:
    return MemoryLegacyAccessRequestPreferenceStore(items={}, order=[])


@dataclass
class CachedLegacyAccessRequestPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAccessRequestPreferenceStore
    entries: dict[str, LegacyAccessRequestPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAccessRequestPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAccessRequestPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAccessRequestPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAccessRequestPreference]:
        return self.inner.list()


def new_cached_legacy_access_request_preference_store(
    inner: MemoryLegacyAccessRequestPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LegacyAccessRequestPreferenceStore:
    return CachedLegacyAccessRequestPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyAccessRequestPreferenceQuery:
    """Selects legacy access request preferences. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAccessRequestPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAccessRequestPreference]) -> list[LegacyAccessRequestPreference]:
        matched: list[LegacyAccessRequestPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_access_request_preferences(
    store: LegacyAccessRequestPreferenceStore,
    query: LegacyAccessRequestPreferenceQuery,
) -> list[LegacyAccessRequestPreference]:
    return query.apply(store.list())


class LegacyAccessRequestPreferenceStep(Protocol):
    """One step of the legacy access request preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAccessRequestPreference, value: float) -> float: ...


@dataclass
class NameLegacyAccessRequestPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyAccessRequestPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyAccessRequestPreferenceSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LegacyAccessRequestPreference, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapLegacyAccessRequestPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyAccessRequestPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyAccessRequestPreferenceEngine:
    """Runs the legacy access request preference steps in order and keeps a trace of each."""

    steps: list[LegacyAccessRequestPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyAccessRequestPreference) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyAccessRequestPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_access_request_preference_engine() -> LegacyAccessRequestPreferenceEngine:
    return LegacyAccessRequestPreferenceEngine(
        steps=[NameLegacyAccessRequestPreferenceAdjuster(factors={"south": 0.9, "central": 0.84}), LegacyAccessRequestPreferenceSequenceOffsetAdjuster(weight=0.43), CapLegacyAccessRequestPreferenceAdjuster(cap=13827.0)],
        trace=[],
        floor=1.2,
        ceiling=88469.5,
    )


@dataclass
class LegacyAccessRequestPreferenceReport:
    """Totals of legacy access request preferences by name."""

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


def build_legacy_access_request_preference_report(
    title: str,
    items: list[LegacyAccessRequestPreference],
    clock: Clock,
) -> LegacyAccessRequestPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAccessRequestPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyAccessRequestPreferenceService:
    """Moves legacy access request preferences through their life cycle and keeps a journal of what it did."""

    store: LegacyAccessRequestPreferenceStore
    validator: LegacyAccessRequestPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: LegacyAccessRequestPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy access request preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyAccessRequestPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy access request preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyAccessRequestPreferenceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy access request preference {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_legacy_access_request_preference_service(
    store: LegacyAccessRequestPreferenceStore,
    clock: Clock,
) -> LegacyAccessRequestPreferenceService:
    return LegacyAccessRequestPreferenceService(
        store=store,
        validator=default_legacy_access_request_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_access_request_preference_engine(),
    )


def classify_legacy_access_request_preference(score: float) -> str:
    """Names the band a legacy access request preference score falls in."""
    if score < 25.4:
        return "elevated"
    if score < 44.9:
        return "medium"
    if score < 93.7:
        return "critical"
    return "high"


def legacy_access_request_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_access_request_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
