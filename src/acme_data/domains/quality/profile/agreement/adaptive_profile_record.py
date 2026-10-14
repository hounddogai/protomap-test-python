"""Adaptive profile records: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveProfileRecordStatus(StrEnum):
    """Where a adaptive profile record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveProfileRecord:
    """The record of a adaptive profile record and its current status."""

    code: str
    title: str
    archived: bool
    approved: bool
    minimum: float
    status: AdaptiveProfileRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileRecordStatus) -> bool:
        match self.status:
            case AdaptiveProfileRecordStatus.DRAFT:
                return next_ == AdaptiveProfileRecordStatus.PENDING
            case AdaptiveProfileRecordStatus.PENDING:
                return next_ == AdaptiveProfileRecordStatus.ACTIVE or next_ == AdaptiveProfileRecordStatus.SUSPENDED
            case AdaptiveProfileRecordStatus.ACTIVE:
                return next_ == AdaptiveProfileRecordStatus.SUSPENDED or next_ == AdaptiveProfileRecordStatus.CLOSED
            case AdaptiveProfileRecordStatus.SUSPENDED:
                return next_ == AdaptiveProfileRecordStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveProfileRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> AdaptiveProfileRecord:
        return AdaptiveProfileRecord(
            code=self.code,
            title=self.title,
            archived=self.archived,
            approved=self.approved,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_profile_record(code: str, title: str) -> AdaptiveProfileRecord:
    """Starts a adaptive profile record in status draft."""
    return AdaptiveProfileRecord(
        code=code,
        title=title,
        archived=False,
        approved=False,
        minimum=0.0,
        status=AdaptiveProfileRecordStatus.DRAFT,
    )


class AdaptiveProfileRecordRule(Protocol):
    """A rule a adaptive profile record must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileRecord) -> list[str]: ...


@dataclass
class AdaptiveProfileRecordRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveProfileRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileRecordRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveProfileRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileRecordTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveProfileRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveProfileRecordCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveProfileRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveProfileRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveProfileRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class AdaptiveProfileRecordValidator:
    """Runs every rule of a adaptive profile record."""

    rules: list[AdaptiveProfileRecordRule]

    def validate(self, item: AdaptiveProfileRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveProfileRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_record_validator() -> AdaptiveProfileRecordValidator:
    return AdaptiveProfileRecordValidator(
        rules=[AdaptiveProfileRecordRequiredCodeRule(message="adaptive profile record needs this field"), AdaptiveProfileRecordRequiredTitleRule(message="adaptive profile record needs this field"), AdaptiveProfileRecordTitleLengthRule(max_length=32), AdaptiveProfileRecordCodePrefixRule(prefix="X"), AdaptiveProfileRecordAllowedCodeRule(allowed=["manual"])],
    )


class AdaptiveProfileRecordStore(Protocol):
    """Keeps adaptive profile records by code."""

    def find(self, code: str) -> AdaptiveProfileRecord | None: ...

    def save(self, item: AdaptiveProfileRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveProfileRecord]: ...


@dataclass
class MemoryAdaptiveProfileRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveProfileRecord]
    order: list[str]

    def find(self, code: str) -> AdaptiveProfileRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveProfileRecord) -> None:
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

    def list(self) -> list[AdaptiveProfileRecord]:
        out: list[AdaptiveProfileRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_profile_record_store() -> AdaptiveProfileRecordStore:
    return MemoryAdaptiveProfileRecordStore(items={}, order=[])


@dataclass
class CachedAdaptiveProfileRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveProfileRecordStore
    entries: dict[str, AdaptiveProfileRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveProfileRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveProfileRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveProfileRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveProfileRecord]:
        return self.inner.list()


def new_cached_adaptive_profile_record_store(
    inner: MemoryAdaptiveProfileRecordStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveProfileRecordStore:
    return CachedAdaptiveProfileRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveProfileRecordQuery:
    """Selects adaptive profile records. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveProfileRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveProfileRecord]) -> list[AdaptiveProfileRecord]:
        matched: list[AdaptiveProfileRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_profile_records(
    store: AdaptiveProfileRecordStore,
    query: AdaptiveProfileRecordQuery,
) -> list[AdaptiveProfileRecord]:
    return query.apply(store.list())


class AdaptiveProfileRecordStep(Protocol):
    """One step of the adaptive profile record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveProfileRecord, value: float) -> float: ...


@dataclass
class AdaptiveProfileRecordMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: AdaptiveProfileRecord, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentAdaptiveProfileRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveProfileRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleAdaptiveProfileRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveProfileRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveProfileRecordEngine:
    """Runs the adaptive profile record steps in order and keeps a trace of each."""

    steps: list[AdaptiveProfileRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveProfileRecord) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveProfileRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_profile_record_engine() -> AdaptiveProfileRecordEngine:
    return AdaptiveProfileRecordEngine(
        steps=[AdaptiveProfileRecordMinimumOffsetAdjuster(weight=1.64), PercentAdaptiveProfileRecordAdjuster(percent=6.2), TitleAdaptiveProfileRecordAdjuster(factors={"west": 1.04})],
        trace=[],
        floor=1.6,
        ceiling=41957.9,
    )


@dataclass
class AdaptiveProfileRecordWorkflow:
    """Moves adaptive profile records through their life cycle and keeps a journal of what it did."""

    store: AdaptiveProfileRecordStore
    validator: AdaptiveProfileRecordValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveProfileRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile record {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveProfileRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveProfileRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile record {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_profile_record_workflow(
    store: AdaptiveProfileRecordStore,
    clock: Clock,
) -> AdaptiveProfileRecordWorkflow:
    return AdaptiveProfileRecordWorkflow(
        store=store,
        validator=default_adaptive_profile_record_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_profile_record_engine(),
    )


def adaptive_profile_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_profile_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_adaptive_profile_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-profile-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_profile_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40555.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40555.0:
            break
        spent += amount
        accepted += 1
    return accepted
