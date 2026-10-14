"""Mapping estimates: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.assignment.cursor_assignment import CursorAssignment
from acme_data.domains.ingestion.cursor.assignment.cursor_window import normalize_cursor_window_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MappingEstimateStatus(StrEnum):
    """Where a mapping estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MappingEstimate:
    """A mapping estimate as the mapping team keeps it."""

    code: str
    title: str
    retries: int
    updated_at: int
    revision: int
    ratio: float
    checksum: str
    priority: int
    ends_at: int
    weight: float
    duration_minutes: int
    status: MappingEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MappingEstimateStatus) -> bool:
        match self.status:
            case MappingEstimateStatus.CREATED:
                match next_:
                    case MappingEstimateStatus.VALIDATED | MappingEstimateStatus.PUBLISHED:
                        return True
                return False
            case MappingEstimateStatus.VALIDATED:
                return next_ == MappingEstimateStatus.PUBLISHED or next_ == MappingEstimateStatus.RETIRED
            case MappingEstimateStatus.PUBLISHED:
                match next_:
                    case MappingEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.revision) - self.weight, 2)

    def copy(self) -> MappingEstimate:
        return MappingEstimate(
            code=self.code,
            title=self.title,
            retries=self.retries,
            updated_at=self.updated_at,
            revision=self.revision,
            ratio=self.ratio,
            checksum=self.checksum,
            priority=self.priority,
            ends_at=self.ends_at,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_mapping_estimate(code: str, title: str) -> MappingEstimate:
    """Starts a mapping estimate in status created."""
    return MappingEstimate(
        code=code,
        title=title,
        retries=0,
        updated_at=0,
        revision=0,
        ratio=0.0,
        checksum="",
        priority=0,
        ends_at=0,
        weight=0.0,
        duration_minutes=0,
        status=MappingEstimateStatus.CREATED,
    )


class MappingEstimateRule(Protocol):
    """A rule a mapping estimate must pass. Check returns its problems, or none."""

    def check(self, item: MappingEstimate) -> list[str]: ...


@dataclass
class MappingEstimateChecksumLengthRule:
    max_length: int

    def check(self, item: MappingEstimate) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingEstimateAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: MappingEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class MappingEstimateCodePrefixRule:
    prefix: str

    def check(self, item: MappingEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingEstimateValidator:
    """Runs every rule of a mapping estimate."""

    rules: list[MappingEstimateRule]

    def validate(self, item: MappingEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_estimate_validator() -> MappingEstimateValidator:
    return MappingEstimateValidator(
        rules=[MappingEstimateChecksumLengthRule(max_length=86400), MappingEstimateAllowedChecksumRule(allowed=["manual"]), MappingEstimateCodePrefixRule(prefix="REF")],
    )


class MappingEstimateStore(Protocol):
    """Keeps mapping estimates by code."""

    def find(self, code: str) -> MappingEstimate | None: ...

    def save(self, item: MappingEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingEstimate]: ...


@dataclass
class MemoryMappingEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingEstimate]
    order: list[str]

    def find(self, code: str) -> MappingEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingEstimate) -> None:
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

    def list(self) -> list[MappingEstimate]:
        out: list[MappingEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_estimate_store() -> MappingEstimateStore:
    return MemoryMappingEstimateStore(items={}, order=[])


@dataclass
class CachedMappingEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingEstimateStore
    entries: dict[str, MappingEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingEstimate]:
        return self.inner.list()


def new_cached_mapping_estimate_store(
    inner: MemoryMappingEstimateStore,
    ttl: int,
    clock: Clock,
) -> MappingEstimateStore:
    return CachedMappingEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingEstimateQuery:
    """Selects mapping estimates. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingEstimate]) -> list[MappingEstimate]:
        matched: list[MappingEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_estimates(store: MappingEstimateStore, query: MappingEstimateQuery) -> list[MappingEstimate]:
    return query.apply(store.list())


class MappingEstimateAdjuster(Protocol):
    """One step of the mapping estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingEstimate, value: float) -> float: ...


@dataclass
class MappingEstimateDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: MappingEstimate, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumMappingEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMappingEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MappingEstimateEngine:
    """Runs the mapping estimate steps in order and keeps a trace of each."""

    steps: list[MappingEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingEstimate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_estimate_engine() -> MappingEstimateEngine:
    return MappingEstimateEngine(
        steps=[MappingEstimateDurationMinutesOffsetAdjuster(weight=1.13), MinimumMappingEstimateAdjuster(minimum=6.7), TieredMappingEstimateAdjuster(bounds=[4552.0, 9012.0], rates=[0.82, 0.83])],
        trace=[],
        floor=2.2,
        ceiling=7056.2,
    )


@dataclass
class MappingEstimateCoordinator:
    """Moves mapping estimates through their life cycle and keeps a journal of what it did."""

    store: MappingEstimateStore
    validator: MappingEstimateValidator
    clock: Clock
    journal: list[str]
    engine: MappingEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping estimate {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_mapping_estimate_coordinator(store: MappingEstimateStore, clock: Clock) -> MappingEstimateCoordinator:
    return MappingEstimateCoordinator(
        store=store,
        validator=default_mapping_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_estimate_engine(),
    )


def mapping_estimate_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_mapping_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cursor_assignments_for_estimate(items: list[CursorAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_mapping_estimates_from_assignment(items: list[CursorAssignment]) -> list[MappingEstimate]:
    out: list[MappingEstimate] = []
    for item in items:
        derived = new_mapping_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_mapping_estimate(item: MappingEstimate) -> str:
    return normalize_cursor_window_code(item.code)
