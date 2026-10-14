"""Consent manifests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ConsentManifestStatus(StrEnum):
    """Where a consent manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentManifest:
    """A consent manifest. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    source: str
    title: str
    row_count: int
    starts_at: int
    status: ConsentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentManifestStatus) -> bool:
        match self.status:
            case ConsentManifestStatus.PLANNED:
                match next_:
                    case ConsentManifestStatus.CANCELLED:
                        return True
                return False
            case ConsentManifestStatus.SCHEDULED:
                return next_ == ConsentManifestStatus.IN_PROGRESS
            case ConsentManifestStatus.IN_PROGRESS:
                match next_:
                    case ConsentManifestStatus.COMPLETED | ConsentManifestStatus.CANCELLED:
                        return True
                return False
            case ConsentManifestStatus.COMPLETED:
                return next_ == ConsentManifestStatus.CANCELLED
        return False

    def move_to(self, next_: ConsentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(float(self.row_count) * float(self.starts_at), 2)

    def copy(self) -> ConsentManifest:
        return ConsentManifest(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            source=self.source,
            title=self.title,
            row_count=self.row_count,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_consent_manifest(code: str, label: str) -> ConsentManifest:
    """Starts a consent manifest in status planned."""
    return ConsentManifest(
        code=code,
        label=label,
        sequence=0,
        source="",
        title="",
        row_count=0,
        starts_at=0,
        status=ConsentManifestStatus.PLANNED,
    )


class ConsentManifestRule(Protocol):
    """A rule a consent manifest must pass. Check returns its problems, or none."""

    def check(self, item: ConsentManifest) -> list[str]: ...


@dataclass
class ConsentManifestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ConsentManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class ConsentManifestCodePrefixRule:
    prefix: str

    def check(self, item: ConsentManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentManifestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ConsentManifest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentManifestRequiredCodeRule:
    message: str

    def check(self, item: ConsentManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentManifestRequiredTitleRule:
    message: str

    def check(self, item: ConsentManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentManifestCodeLengthRule:
    max_length: int

    def check(self, item: ConsentManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentManifestValidator:
    """Runs every rule of a consent manifest."""

    rules: list[ConsentManifestRule]

    def validate(self, item: ConsentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_manifest_validator() -> ConsentManifestValidator:
    return ConsentManifestValidator(
        rules=[ConsentManifestAllowedTitleRule(allowed=["scheduled"]), ConsentManifestCodePrefixRule(prefix="OPS"), ConsentManifestRowCountRangeRule(min=64, max=86400), ConsentManifestRequiredCodeRule(message="consent manifest needs a value"), ConsentManifestRequiredTitleRule(message="consent manifest needs a value"), ConsentManifestCodeLengthRule(max_length=16)],
    )


class ConsentManifestStore(Protocol):
    """Keeps consent manifests by code."""

    def find(self, code: str) -> ConsentManifest | None: ...

    def save(self, item: ConsentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentManifest]: ...


@dataclass
class MemoryConsentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentManifest]
    order: list[str]

    def find(self, code: str) -> ConsentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentManifest) -> None:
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

    def list(self) -> list[ConsentManifest]:
        out: list[ConsentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_manifest_store() -> ConsentManifestStore:
    return MemoryConsentManifestStore(items={}, order=[])


@dataclass
class CachedConsentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentManifestStore
    entries: dict[str, ConsentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentManifest]:
        return self.inner.list()


def new_cached_consent_manifest_store(
    inner: MemoryConsentManifestStore,
    ttl: int,
    clock: Clock,
) -> ConsentManifestStore:
    return CachedConsentManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentManifestQuery:
    """Selects consent manifests. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentManifest]) -> list[ConsentManifest]:
        matched: list[ConsentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_manifests(store: ConsentManifestStore, query: ConsentManifestQuery) -> list[ConsentManifest]:
    return query.apply(store.list())


class ConsentManifestFactor(Protocol):
    """One step of the consent manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentManifest, value: float) -> float: ...


@dataclass
class MinimumConsentManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceConsentManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ConsentManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentConsentManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentManifestStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ConsentManifest, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class RoundingConsentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsentManifestEngine:
    """Runs the consent manifest steps in order and keeps a trace of each."""

    steps: list[ConsentManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentManifest) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ConsentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_manifest_engine() -> ConsentManifestEngine:
    return ConsentManifestEngine(
        steps=[MinimumConsentManifestAdjuster(minimum=26.9), SourceConsentManifestAdjuster(factors={"south": 0.82, "east": 1.2}), PercentConsentManifestAdjuster(percent=-23.0), ConsentManifestStartsAtOffsetAdjuster(weight=0.83), RoundingConsentManifestAdjuster(step=0.05)],
        trace=[],
        floor=2.0,
        ceiling=1646.4,
    )


@dataclass
class ConsentManifestManager:
    """Moves consent manifests through their life cycle and keeps a journal of what it did."""

    store: ConsentManifestStore
    validator: ConsentManifestValidator
    clock: Clock
    journal: list[str]
    engine: ConsentManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent manifest {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consent_manifest_manager(store: ConsentManifestStore, clock: Clock) -> ConsentManifestManager:
    return ConsentManifestManager(
        store=store,
        validator=default_consent_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_manifest_engine(),
    )


def merge_consent_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
