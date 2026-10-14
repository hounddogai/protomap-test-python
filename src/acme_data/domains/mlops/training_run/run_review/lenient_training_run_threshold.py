"""Lenient training run thresholds: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientTrainingRunThresholdStatus(StrEnum):
    """Where a lenient training run threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientTrainingRunThreshold:
    """A lenient training run threshold as the training run team keeps it."""

    code: str
    title: str
    quantity: int
    ends_at: int
    drift: float
    ceiling: float
    sample_rate: float
    threshold: float
    unit: str
    limit: int
    attributes: dict[str, str]
    status: LenientTrainingRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTrainingRunThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientTrainingRunThresholdStatus) -> bool:
        match self.status:
            case LenientTrainingRunThresholdStatus.CREATED:
                return next_ == LenientTrainingRunThresholdStatus.VALIDATED
            case LenientTrainingRunThresholdStatus.VALIDATED:
                return next_ == LenientTrainingRunThresholdStatus.RETIRED
            case LenientTrainingRunThresholdStatus.PUBLISHED:
                match next_:
                    case LenientTrainingRunThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTrainingRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient training run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.ceiling - self.drift, 2)

    def copy(self) -> LenientTrainingRunThreshold:
        return LenientTrainingRunThreshold(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            ends_at=self.ends_at,
            drift=self.drift,
            ceiling=self.ceiling,
            sample_rate=self.sample_rate,
            threshold=self.threshold,
            unit=self.unit,
            limit=self.limit,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_training_run_threshold(code: str, title: str) -> LenientTrainingRunThreshold:
    """Starts a lenient training run threshold in status created."""
    return LenientTrainingRunThreshold(
        code=code,
        title=title,
        quantity=0,
        ends_at=0,
        drift=0.0,
        ceiling=0.0,
        sample_rate=0.0,
        threshold=0.0,
        unit="",
        limit=0,
        attributes={},
        status=LenientTrainingRunThresholdStatus.CREATED,
    )


class LenientTrainingRunThresholdRule(Protocol):
    """A rule a lenient training run threshold must pass. Check returns its problems, or none."""

    def check(self, item: LenientTrainingRunThreshold) -> list[str]: ...


@dataclass
class LenientTrainingRunThresholdUnitLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunThreshold) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunThresholdRequiredTitleRule:
    message: str

    def check(self, item: LenientTrainingRunThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunThresholdDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientTrainingRunThreshold) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientTrainingRunThresholdQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientTrainingRunThreshold) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTrainingRunThresholdTitleLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LenientTrainingRunThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTrainingRunThresholdValidator:
    """Runs every rule of a lenient training run threshold."""

    rules: list[LenientTrainingRunThresholdRule]

    def validate(self, item: LenientTrainingRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientTrainingRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTrainingRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_training_run_threshold_validator() -> LenientTrainingRunThresholdValidator:
    return LenientTrainingRunThresholdValidator(
        rules=[LenientTrainingRunThresholdUnitLengthRule(max_length=3600), LenientTrainingRunThresholdRequiredTitleRule(message="lenient training run threshold needs an entry"), LenientTrainingRunThresholdDriftRangeRule(min=1.1, max=1402.3), LenientTrainingRunThresholdQuantityRangeRule(min=3600, max=86400), LenientTrainingRunThresholdTitleLengthRule(max_length=3600), LenientTrainingRunThresholdCodePrefixRule(prefix="X")],
    )


class LenientTrainingRunThresholdStore(Protocol):
    """Keeps lenient training run thresholds by code."""

    def find(self, code: str) -> LenientTrainingRunThreshold | None: ...

    def save(self, item: LenientTrainingRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTrainingRunThreshold]: ...


@dataclass
class MemoryLenientTrainingRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTrainingRunThreshold]
    order: list[str]

    def find(self, code: str) -> LenientTrainingRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTrainingRunThreshold) -> None:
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

    def list(self) -> list[LenientTrainingRunThreshold]:
        out: list[LenientTrainingRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_training_run_threshold_store() -> LenientTrainingRunThresholdStore:
    return MemoryLenientTrainingRunThresholdStore(items={}, order=[])


@dataclass
class CachedLenientTrainingRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTrainingRunThresholdStore
    entries: dict[str, LenientTrainingRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTrainingRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTrainingRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTrainingRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTrainingRunThreshold]:
        return self.inner.list()


def new_cached_lenient_training_run_threshold_store(
    inner: MemoryLenientTrainingRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> LenientTrainingRunThresholdStore:
    return CachedLenientTrainingRunThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTrainingRunThresholdQuery:
    """Selects lenient training run thresholds. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTrainingRunThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTrainingRunThreshold]) -> list[LenientTrainingRunThreshold]:
        matched: list[LenientTrainingRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_training_run_thresholds(
    store: LenientTrainingRunThresholdStore,
    query: LenientTrainingRunThresholdQuery,
) -> list[LenientTrainingRunThreshold]:
    return query.apply(store.list())


@dataclass
class LenientTrainingRunThresholdCoordinator:
    """Moves lenient training run thresholds through their life cycle and keeps a journal of what it did."""

    store: LenientTrainingRunThresholdStore
    validator: LenientTrainingRunThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient training run threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientTrainingRunThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient training run threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientTrainingRunThresholdStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_training_run_threshold_coordinator(
    store: LenientTrainingRunThresholdStore,
    clock: Clock,
) -> LenientTrainingRunThresholdCoordinator:
    return LenientTrainingRunThresholdCoordinator(
        store=store,
        validator=default_lenient_training_run_threshold_validator(),
        clock=clock,
        journal=[],
    )


def lenient_training_run_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_lenient_training_run_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-training-run-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_training_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_training_run_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
