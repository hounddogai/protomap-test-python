"""Fallback classification preferences: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class FallbackClassificationPreferenceStatus(StrEnum):
    """Where a fallback classification preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackClassificationPreference:
    """A fallback classification preference as the classification team keeps it."""

    code: str
    name: str
    column: str
    priority: int
    external_ref: str
    partition: str
    accuracy: float
    pinned: bool
    status: FallbackClassificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackClassificationPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackClassificationPreferenceStatus) -> bool:
        match self.status:
            case FallbackClassificationPreferenceStatus.CREATED:
                return next_ == FallbackClassificationPreferenceStatus.PUBLISHED
            case FallbackClassificationPreferenceStatus.VALIDATED:
                match next_:
                    case FallbackClassificationPreferenceStatus.PUBLISHED:
                        return True
                return False
            case FallbackClassificationPreferenceStatus.PUBLISHED:
                return next_ == FallbackClassificationPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: FallbackClassificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback classification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback classification preference'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.priority) - self.accuracy, 2)

    def copy(self) -> FallbackClassificationPreference:
        return FallbackClassificationPreference(
            code=self.code,
            name=self.name,
            column=self.column,
            priority=self.priority,
            external_ref=self.external_ref,
            partition=self.partition,
            accuracy=self.accuracy,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_classification_preference(code: str, name: str) -> FallbackClassificationPreference:
    """Starts a fallback classification preference in status created."""
    return FallbackClassificationPreference(
        code=code,
        name=name,
        column="",
        priority=0,
        external_ref="",
        partition="",
        accuracy=0.0,
        pinned=False,
        status=FallbackClassificationPreferenceStatus.CREATED,
    )


class FallbackClassificationPreferenceRule(Protocol):
    """A rule a fallback classification preference must pass. Check returns its problems, or none."""

    def check(self, item: FallbackClassificationPreference) -> list[str]: ...


@dataclass
class FallbackClassificationPreferenceAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: FallbackClassificationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is out of range"]
        return []


@dataclass
class FallbackClassificationPreferenceRequiredExternalRefRule:
    message: str

    def check(self, item: FallbackClassificationPreference) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackClassificationPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: FallbackClassificationPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackClassificationPreferenceValidator:
    """Runs every rule of a fallback classification preference."""

    rules: list[FallbackClassificationPreferenceRule]

    def validate(self, item: FallbackClassificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackClassificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackClassificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_classification_preference_validator() -> FallbackClassificationPreferenceValidator:
    return FallbackClassificationPreferenceValidator(
        rules=[FallbackClassificationPreferenceAllowedExternalRefRule(allowed=[]), FallbackClassificationPreferenceRequiredExternalRefRule(message="fallback classification preference needs this field"), FallbackClassificationPreferenceCodePrefixRule(prefix="REF")],
    )


class FallbackClassificationPreferenceStore(Protocol):
    """Keeps fallback classification preferences by code."""

    def find(self, code: str) -> FallbackClassificationPreference | None: ...

    def save(self, item: FallbackClassificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackClassificationPreference]: ...


@dataclass
class MemoryFallbackClassificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackClassificationPreference]
    order: list[str]

    def find(self, code: str) -> FallbackClassificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackClassificationPreference) -> None:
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

    def list(self) -> list[FallbackClassificationPreference]:
        out: list[FallbackClassificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_classification_preference_store() -> FallbackClassificationPreferenceStore:
    return MemoryFallbackClassificationPreferenceStore(items={}, order=[])


@dataclass
class CachedFallbackClassificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackClassificationPreferenceStore
    entries: dict[str, FallbackClassificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackClassificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackClassificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackClassificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackClassificationPreference]:
        return self.inner.list()


def new_cached_fallback_classification_preference_store(
    inner: MemoryFallbackClassificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FallbackClassificationPreferenceStore:
    return CachedFallbackClassificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackClassificationPreferenceQuery:
    """Selects fallback classification preferences. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackClassificationPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackClassificationPreference]) -> list[FallbackClassificationPreference]:
        matched: list[FallbackClassificationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_classification_preferences(
    store: FallbackClassificationPreferenceStore,
    query: FallbackClassificationPreferenceQuery,
) -> list[FallbackClassificationPreference]:
    return query.apply(store.list())


class FallbackClassificationPreferenceAdjuster(Protocol):
    """One step of the fallback classification preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackClassificationPreference, value: float) -> float: ...


@dataclass
class PercentFallbackClassificationPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackClassificationPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackClassificationPreferenceAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: FallbackClassificationPreference, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FlaggedFallbackClassificationPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackClassificationPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackClassificationPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackClassificationPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackClassificationPreferenceEngine:
    """Runs the fallback classification preference steps in order and keeps a trace of each."""

    steps: list[FallbackClassificationPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackClassificationPreference) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[FallbackClassificationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_classification_preference_engine(flags: Registry) -> FallbackClassificationPreferenceEngine:
    return FallbackClassificationPreferenceEngine(
        steps=[PercentFallbackClassificationPreferenceAdjuster(percent=3.3), FallbackClassificationPreferenceAccuracyOffsetAdjuster(weight=1.7), FlaggedFallbackClassificationPreferenceAdjuster(flags=flags, flag="fallback-classification-preference-lenient", percent=-3.7), MinimumFallbackClassificationPreferenceAdjuster(minimum=6.0)],
        trace=[],
        floor=0.5,
        ceiling=11137.6,
    )


@dataclass
class FallbackClassificationPreferenceWorkflow:
    """Moves fallback classification preferences through their life cycle and keeps a journal of what it did."""

    store: FallbackClassificationPreferenceStore
    validator: FallbackClassificationPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackClassificationPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback classification preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackClassificationPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback classification preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackClassificationPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback classification preference {code} not found")
        result = self.engine.compute(item)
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


def new_fallback_classification_preference_workflow(
    store: FallbackClassificationPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> FallbackClassificationPreferenceWorkflow:
    return FallbackClassificationPreferenceWorkflow(
        store=store,
        validator=default_fallback_classification_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_classification_preference_engine(flags),
    )


def fallback_classification_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_fallback_classification_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
