"""Fallback glossary term exceptions: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackGlossaryTermExceptionStatus(StrEnum):
    """Where a fallback glossary term exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackGlossaryTermException:
    """The record of a fallback glossary term exception and its current status."""

    code: str
    label: str
    accuracy: float
    owner_id: str
    budget: float
    limit: int
    external_ref: str
    drift: float
    schema_version: int
    sample_rate: float
    threshold: float
    status: FallbackGlossaryTermExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGlossaryTermExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackGlossaryTermExceptionStatus) -> bool:
        match self.status:
            case FallbackGlossaryTermExceptionStatus.IDLE:
                return next_ == FallbackGlossaryTermExceptionStatus.WARMING
            case FallbackGlossaryTermExceptionStatus.WARMING:
                return next_ == FallbackGlossaryTermExceptionStatus.DRAINING or next_ == FallbackGlossaryTermExceptionStatus.STOPPED
            case FallbackGlossaryTermExceptionStatus.READY:
                match next_:
                    case FallbackGlossaryTermExceptionStatus.DRAINING | FallbackGlossaryTermExceptionStatus.STOPPED:
                        return True
                return False
            case FallbackGlossaryTermExceptionStatus.DRAINING:
                return next_ == FallbackGlossaryTermExceptionStatus.STOPPED
        return False

    def move_to(self, next_: FallbackGlossaryTermExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback glossary term exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(self.sample_rate - float(self.limit), 2)

    def copy(self) -> FallbackGlossaryTermException:
        return FallbackGlossaryTermException(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            budget=self.budget,
            limit=self.limit,
            external_ref=self.external_ref,
            drift=self.drift,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_glossary_term_exception(code: str, label: str) -> FallbackGlossaryTermException:
    """Starts a fallback glossary term exception in status idle."""
    return FallbackGlossaryTermException(
        code=code,
        label=label,
        accuracy=0.0,
        owner_id="",
        budget=0.0,
        limit=0,
        external_ref="",
        drift=0.0,
        schema_version=0,
        sample_rate=0.0,
        threshold=0.0,
        status=FallbackGlossaryTermExceptionStatus.IDLE,
    )


class FallbackGlossaryTermExceptionRule(Protocol):
    """A rule a fallback glossary term exception must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGlossaryTermException) -> list[str]: ...


@dataclass
class FallbackGlossaryTermExceptionRequiredOwnerIdRule:
    message: str

    def check(self, item: FallbackGlossaryTermException) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGlossaryTermExceptionLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGlossaryTermException) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGlossaryTermExceptionRequiredCodeRule:
    message: str

    def check(self, item: FallbackGlossaryTermException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGlossaryTermExceptionOwnerIdLengthRule:
    max_length: int

    def check(self, item: FallbackGlossaryTermException) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGlossaryTermExceptionAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: FallbackGlossaryTermException) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGlossaryTermExceptionValidator:
    """Runs every rule of a fallback glossary term exception."""

    rules: list[FallbackGlossaryTermExceptionRule]

    def validate(self, item: FallbackGlossaryTermException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackGlossaryTermException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGlossaryTermException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_glossary_term_exception_validator() -> FallbackGlossaryTermExceptionValidator:
    return FallbackGlossaryTermExceptionValidator(
        rules=[FallbackGlossaryTermExceptionRequiredOwnerIdRule(message="fallback glossary term exception needs an entry"), FallbackGlossaryTermExceptionLimitRangeRule(min=16, max=86400), FallbackGlossaryTermExceptionRequiredCodeRule(message="fallback glossary term exception needs this field"), FallbackGlossaryTermExceptionOwnerIdLengthRule(max_length=255), FallbackGlossaryTermExceptionAccuracyRangeRule(min=3.6, max=1612.2)],
    )


class FallbackGlossaryTermExceptionStore(Protocol):
    """Keeps fallback glossary term exceptions by code."""

    def find(self, code: str) -> FallbackGlossaryTermException | None: ...

    def save(self, item: FallbackGlossaryTermException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGlossaryTermException]: ...


@dataclass
class MemoryFallbackGlossaryTermExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGlossaryTermException]
    order: list[str]

    def find(self, code: str) -> FallbackGlossaryTermException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGlossaryTermException) -> None:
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

    def list(self) -> list[FallbackGlossaryTermException]:
        out: list[FallbackGlossaryTermException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_glossary_term_exception_store() -> FallbackGlossaryTermExceptionStore:
    return MemoryFallbackGlossaryTermExceptionStore(items={}, order=[])


@dataclass
class CachedFallbackGlossaryTermExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGlossaryTermExceptionStore
    entries: dict[str, FallbackGlossaryTermException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGlossaryTermException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGlossaryTermException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGlossaryTermException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGlossaryTermException]:
        return self.inner.list()


def new_cached_fallback_glossary_term_exception_store(
    inner: MemoryFallbackGlossaryTermExceptionStore,
    ttl: int,
    clock: Clock,
) -> FallbackGlossaryTermExceptionStore:
    return CachedFallbackGlossaryTermExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGlossaryTermExceptionQuery:
    """Selects fallback glossary term exceptions. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGlossaryTermException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGlossaryTermException]) -> list[FallbackGlossaryTermException]:
        matched: list[FallbackGlossaryTermException] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_glossary_term_exceptions(
    store: FallbackGlossaryTermExceptionStore,
    query: FallbackGlossaryTermExceptionQuery,
) -> list[FallbackGlossaryTermException]:
    return query.apply(store.list())


def fallback_glossary_term_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_fallback_glossary_term_exception_code(code: str) -> str:
    """Puts a fallback glossary term exception code in its canonical FGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FGTE-"):
        return clean
    return f"FGTE-{clean.replace(' ', '-')}"


def probe_fallback_glossary_term_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-glossary-term-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_glossary_term_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
