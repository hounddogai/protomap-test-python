"""Quarantine thresholds: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineThresholdStatus(StrEnum):
    """Where a quarantine threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QuarantineThreshold:
    """A quarantine threshold as the quarantine team keeps it."""

    code: str
    name: str
    minimum: float
    rate: float
    summary: str
    starts_at: int
    schema_version: int
    floor_value: float
    margin: float
    status: QuarantineThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QuarantineThresholdStatus) -> bool:
        match self.status:
            case QuarantineThresholdStatus.DRAFT:
                match next_:
                    case QuarantineThresholdStatus.ACTIVE | QuarantineThresholdStatus.SUSPENDED:
                        return True
                return False
            case QuarantineThresholdStatus.PENDING:
                match next_:
                    case QuarantineThresholdStatus.ACTIVE | QuarantineThresholdStatus.CLOSED:
                        return True
                return False
            case QuarantineThresholdStatus.ACTIVE:
                return next_ == QuarantineThresholdStatus.SUSPENDED
            case QuarantineThresholdStatus.SUSPENDED:
                match next_:
                    case QuarantineThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(self.rate - self.floor_value, 2)

    def copy(self) -> QuarantineThreshold:
        return QuarantineThreshold(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            rate=self.rate,
            summary=self.summary,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_quarantine_threshold(code: str, name: str) -> QuarantineThreshold:
    """Starts a quarantine threshold in status draft."""
    return QuarantineThreshold(
        code=code,
        name=name,
        minimum=0.0,
        rate=0.0,
        summary="",
        starts_at=0,
        schema_version=0,
        floor_value=0.0,
        margin=0.0,
        status=QuarantineThresholdStatus.DRAFT,
    )


class QuarantineThresholdRule(Protocol):
    """A rule a quarantine threshold must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineThreshold) -> list[str]: ...


@dataclass
class QuarantineThresholdCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineThresholdRequiredSummaryRule:
    message: str

    def check(self, item: QuarantineThreshold) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineThresholdRequiredNameRule:
    message: str

    def check(self, item: QuarantineThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineThresholdSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineThreshold) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineThresholdNameLengthRule:
    max_length: int

    def check(self, item: QuarantineThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineThresholdRequiredCodeRule:
    message: str

    def check(self, item: QuarantineThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineThresholdValidator:
    """Runs every rule of a quarantine threshold."""

    rules: list[QuarantineThresholdRule]

    def validate(self, item: QuarantineThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_threshold_validator() -> QuarantineThresholdValidator:
    return QuarantineThresholdValidator(
        rules=[QuarantineThresholdCodeLengthRule(max_length=120), QuarantineThresholdRequiredSummaryRule(message="quarantine threshold needs an entry"), QuarantineThresholdRequiredNameRule(message="quarantine threshold needs a value"), QuarantineThresholdSchemaVersionRangeRule(min=32, max=86400), QuarantineThresholdNameLengthRule(max_length=86400), QuarantineThresholdRequiredCodeRule(message="quarantine threshold needs a value")],
    )


class QuarantineThresholdStore(Protocol):
    """Keeps quarantine thresholds by code."""

    def find(self, code: str) -> QuarantineThreshold | None: ...

    def save(self, item: QuarantineThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineThreshold]: ...


@dataclass
class MemoryQuarantineThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineThreshold]
    order: list[str]

    def find(self, code: str) -> QuarantineThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineThreshold) -> None:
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

    def list(self) -> list[QuarantineThreshold]:
        out: list[QuarantineThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_threshold_store() -> QuarantineThresholdStore:
    return MemoryQuarantineThresholdStore(items={}, order=[])


@dataclass
class CachedQuarantineThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineThresholdStore
    entries: dict[str, QuarantineThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineThreshold]:
        return self.inner.list()


def new_cached_quarantine_threshold_store(
    inner: MemoryQuarantineThresholdStore,
    ttl: int,
    clock: Clock,
) -> QuarantineThresholdStore:
    return CachedQuarantineThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineThresholdQuery:
    """Selects quarantine thresholds. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineThreshold]) -> list[QuarantineThreshold]:
        matched: list[QuarantineThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_thresholds(
    store: QuarantineThresholdStore,
    query: QuarantineThresholdQuery,
) -> list[QuarantineThreshold]:
    return query.apply(store.list())


class QuarantineThresholdModifier(Protocol):
    """One step of the quarantine threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineThreshold, value: float) -> float: ...


@dataclass
class FlaggedQuarantineThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQuarantineThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentQuarantineThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQuarantineThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineThresholdEngine:
    """Runs the quarantine threshold steps in order and keeps a trace of each."""

    steps: list[QuarantineThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineThreshold) -> float:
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

    def evaluate_all(self, items: list[QuarantineThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_threshold_engine(flags: Registry) -> QuarantineThresholdEngine:
    return QuarantineThresholdEngine(
        steps=[FlaggedQuarantineThresholdAdjuster(flags=flags, flag="quarantine-threshold-capped", percent=-1.9), TieredQuarantineThresholdAdjuster(bounds=[1227.0, 2239.0, 4059.0, 5156.0], rates=[0.88, 1.2, 0.91, 0.81]), PercentQuarantineThresholdAdjuster(percent=-7.9), MinimumQuarantineThresholdAdjuster(minimum=13.2)],
        trace=[],
        floor=0.9,
        ceiling=11966.0,
    )


@dataclass
class QuarantineThresholdReport:
    """Totals of quarantine thresholds by name."""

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


def build_quarantine_threshold_report(
    title: str,
    items: list[QuarantineThreshold],
    clock: Clock,
) -> QuarantineThresholdReport:
    groups: dict[str, list[QuarantineThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return QuarantineThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineThresholdManager:
    """Moves quarantine thresholds through their life cycle and keeps a journal of what it did."""

    store: QuarantineThresholdStore
    validator: QuarantineThresholdValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine threshold {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_quarantine_threshold_manager(
    store: QuarantineThresholdStore,
    clock: Clock,
    flags: Registry,
) -> QuarantineThresholdManager:
    return QuarantineThresholdManager(
        store=store,
        validator=default_quarantine_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_threshold_engine(flags),
    )


def quarantine_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def quarantine_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_quarantine_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
