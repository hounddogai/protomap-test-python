"""Adaptive dead letter audits: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AdaptiveDeadLetterAuditStatus(StrEnum):
    """Where a adaptive dead letter audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveDeadLetterAudit:
    """One adaptive dead letter audit, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    window_days: int
    null_ratio: float
    batch_size: int
    pinned: bool
    amount: float
    score: float
    updated_at: int
    status: AdaptiveDeadLetterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeadLetterAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeadLetterAuditStatus) -> bool:
        match self.status:
            case AdaptiveDeadLetterAuditStatus.PLANNED:
                match next_:
                    case AdaptiveDeadLetterAuditStatus.SCHEDULED | AdaptiveDeadLetterAuditStatus.COMPLETED:
                        return True
                return False
            case AdaptiveDeadLetterAuditStatus.SCHEDULED:
                match next_:
                    case AdaptiveDeadLetterAuditStatus.IN_PROGRESS | AdaptiveDeadLetterAuditStatus.CANCELLED:
                        return True
                return False
            case AdaptiveDeadLetterAuditStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveDeadLetterAuditStatus.COMPLETED | AdaptiveDeadLetterAuditStatus.CANCELLED:
                        return True
                return False
            case AdaptiveDeadLetterAuditStatus.COMPLETED:
                return next_ == AdaptiveDeadLetterAuditStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveDeadLetterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dead letter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio - self.score, 2)

    def copy(self) -> AdaptiveDeadLetterAudit:
        return AdaptiveDeadLetterAudit(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            batch_size=self.batch_size,
            pinned=self.pinned,
            amount=self.amount,
            score=self.score,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_dead_letter_audit(code: str, name: str) -> AdaptiveDeadLetterAudit:
    """Starts a adaptive dead letter audit in status planned."""
    return AdaptiveDeadLetterAudit(
        code=code,
        name=name,
        checksum="",
        window_days=0,
        null_ratio=0.0,
        batch_size=0,
        pinned=False,
        amount=0.0,
        score=0.0,
        updated_at=0,
        status=AdaptiveDeadLetterAuditStatus.PLANNED,
    )


class AdaptiveDeadLetterAuditRule(Protocol):
    """A rule a adaptive dead letter audit must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeadLetterAudit) -> list[str]: ...


@dataclass
class AdaptiveDeadLetterAuditRequiredNameRule:
    message: str

    def check(self, item: AdaptiveDeadLetterAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeadLetterAuditRequiredChecksumRule:
    message: str

    def check(self, item: AdaptiveDeadLetterAudit) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeadLetterAuditBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDeadLetterAudit) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDeadLetterAuditChecksumLengthRule:
    max_length: int

    def check(self, item: AdaptiveDeadLetterAudit) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDeadLetterAuditValidator:
    """Runs every rule of a adaptive dead letter audit."""

    rules: list[AdaptiveDeadLetterAuditRule]

    def validate(self, item: AdaptiveDeadLetterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDeadLetterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeadLetterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dead_letter_audit_validator() -> AdaptiveDeadLetterAuditValidator:
    return AdaptiveDeadLetterAuditValidator(
        rules=[AdaptiveDeadLetterAuditRequiredNameRule(message="adaptive dead letter audit needs an entry"), AdaptiveDeadLetterAuditRequiredChecksumRule(message="adaptive dead letter audit needs an entry"), AdaptiveDeadLetterAuditBatchSizeRangeRule(min=32, max=80), AdaptiveDeadLetterAuditChecksumLengthRule(max_length=80)],
    )


class AdaptiveDeadLetterAuditStore(Protocol):
    """Keeps adaptive dead letter audits by code."""

    def find(self, code: str) -> AdaptiveDeadLetterAudit | None: ...

    def save(self, item: AdaptiveDeadLetterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDeadLetterAudit]: ...


@dataclass
class MemoryAdaptiveDeadLetterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDeadLetterAudit]
    order: list[str]

    def find(self, code: str) -> AdaptiveDeadLetterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDeadLetterAudit) -> None:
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

    def list(self) -> list[AdaptiveDeadLetterAudit]:
        out: list[AdaptiveDeadLetterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dead_letter_audit_store() -> AdaptiveDeadLetterAuditStore:
    return MemoryAdaptiveDeadLetterAuditStore(items={}, order=[])


@dataclass
class CachedAdaptiveDeadLetterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDeadLetterAuditStore
    entries: dict[str, AdaptiveDeadLetterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDeadLetterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDeadLetterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDeadLetterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDeadLetterAudit]:
        return self.inner.list()


def new_cached_adaptive_dead_letter_audit_store(
    inner: MemoryAdaptiveDeadLetterAuditStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDeadLetterAuditStore:
    return CachedAdaptiveDeadLetterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDeadLetterAuditQuery:
    """Selects adaptive dead letter audits. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDeadLetterAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDeadLetterAudit]) -> list[AdaptiveDeadLetterAudit]:
        matched: list[AdaptiveDeadLetterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dead_letter_audits(
    store: AdaptiveDeadLetterAuditStore,
    query: AdaptiveDeadLetterAuditQuery,
) -> list[AdaptiveDeadLetterAudit]:
    return query.apply(store.list())


class AdaptiveDeadLetterAuditFactor(Protocol):
    """One step of the adaptive dead letter audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDeadLetterAudit, value: float) -> float: ...


@dataclass
class TieredAdaptiveDeadLetterAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDeadLetterAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveDeadLetterAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDeadLetterAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameAdaptiveDeadLetterAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveDeadLetterAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveDeadLetterAuditNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: AdaptiveDeadLetterAudit, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapAdaptiveDeadLetterAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDeadLetterAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveDeadLetterAuditEngine:
    """Runs the adaptive dead letter audit steps in order and keeps a trace of each."""

    steps: list[AdaptiveDeadLetterAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveDeadLetterAudit) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[AdaptiveDeadLetterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_dead_letter_audit_engine() -> AdaptiveDeadLetterAuditEngine:
    return AdaptiveDeadLetterAuditEngine(
        steps=[TieredAdaptiveDeadLetterAuditAdjuster(bounds=[5191.0, 6883.0, 9090.0, 9485.0], rates=[0.8, 0.86, 1.09, 0.95]), PercentAdaptiveDeadLetterAuditAdjuster(percent=11.4), NameAdaptiveDeadLetterAuditAdjuster(factors={"online": 1.13}), AdaptiveDeadLetterAuditNullRatioOffsetAdjuster(weight=0.7), CapAdaptiveDeadLetterAuditAdjuster(cap=42213.0)],
        trace=[],
        floor=3.2,
        ceiling=44286.9,
    )


@dataclass
class AdaptiveDeadLetterAuditService:
    """Moves adaptive dead letter audits through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDeadLetterAuditStore
    validator: AdaptiveDeadLetterAuditValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDeadLetterAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDeadLetterAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDeadLetterAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_dead_letter_audit_service(
    store: AdaptiveDeadLetterAuditStore,
    clock: Clock,
) -> AdaptiveDeadLetterAuditService:
    return AdaptiveDeadLetterAuditService(
        store=store,
        validator=default_adaptive_dead_letter_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_dead_letter_audit_engine(),
    )


def adaptive_dead_letter_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_adaptive_dead_letter_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
