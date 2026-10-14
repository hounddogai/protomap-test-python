"""Consent snapshots: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.digest.consent_quota import ConsentQuota
from acme_data.domains.governance.consent.digest.consent_rule import consent_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ConsentSnapshotStatus(StrEnum):
    """Where a consent snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsentSnapshot:
    """The record of a consent snapshot and its current status."""

    code: str
    title: str
    partition: str
    freshness_hours: int
    schema_version: int
    category: str
    model_id: str
    label: str
    timezone: str
    quantity: int
    status: ConsentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentSnapshotStatus) -> bool:
        match self.status:
            case ConsentSnapshotStatus.CREATED:
                match next_:
                    case ConsentSnapshotStatus.VALIDATED | ConsentSnapshotStatus.RETIRED:
                        return True
                return False
            case ConsentSnapshotStatus.VALIDATED:
                match next_:
                    case ConsentSnapshotStatus.PUBLISHED | ConsentSnapshotStatus.RETIRED:
                        return True
                return False
            case ConsentSnapshotStatus.PUBLISHED:
                match next_:
                    case ConsentSnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) + float(self.schema_version), 2)

    def copy(self) -> ConsentSnapshot:
        return ConsentSnapshot(
            code=self.code,
            title=self.title,
            partition=self.partition,
            freshness_hours=self.freshness_hours,
            schema_version=self.schema_version,
            category=self.category,
            model_id=self.model_id,
            label=self.label,
            timezone=self.timezone,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consent_snapshot(code: str, title: str) -> ConsentSnapshot:
    """Starts a consent snapshot in status created."""
    return ConsentSnapshot(
        code=code,
        title=title,
        partition="",
        freshness_hours=0,
        schema_version=0,
        category="",
        model_id="",
        label="",
        timezone="",
        quantity=0,
        status=ConsentSnapshotStatus.CREATED,
    )


class ConsentSnapshotRule(Protocol):
    """A rule a consent snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ConsentSnapshot) -> list[str]: ...


@dataclass
class ConsentSnapshotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ConsentSnapshot) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: ConsentSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentSnapshotRequiredPartitionRule:
    message: str

    def check(self, item: ConsentSnapshot) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentSnapshotValidator:
    """Runs every rule of a consent snapshot."""

    rules: list[ConsentSnapshotRule]

    def validate(self, item: ConsentSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_snapshot_validator() -> ConsentSnapshotValidator:
    return ConsentSnapshotValidator(
        rules=[ConsentSnapshotFreshnessHoursRangeRule(min=16, max=86400), ConsentSnapshotCodeLengthRule(max_length=32), ConsentSnapshotRequiredPartitionRule(message="consent snapshot needs this field")],
    )


class ConsentSnapshotStore(Protocol):
    """Keeps consent snapshots by code."""

    def find(self, code: str) -> ConsentSnapshot | None: ...

    def save(self, item: ConsentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentSnapshot]: ...


@dataclass
class MemoryConsentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentSnapshot]
    order: list[str]

    def find(self, code: str) -> ConsentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentSnapshot) -> None:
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

    def list(self) -> list[ConsentSnapshot]:
        out: list[ConsentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_snapshot_store() -> ConsentSnapshotStore:
    return MemoryConsentSnapshotStore(items={}, order=[])


@dataclass
class CachedConsentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentSnapshotStore
    entries: dict[str, ConsentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentSnapshot]:
        return self.inner.list()


def new_cached_consent_snapshot_store(
    inner: MemoryConsentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ConsentSnapshotStore:
    return CachedConsentSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentSnapshotQuery:
    """Selects consent snapshots. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentSnapshot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentSnapshot]) -> list[ConsentSnapshot]:
        matched: list[ConsentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_snapshots(store: ConsentSnapshotStore, query: ConsentSnapshotQuery) -> list[ConsentSnapshot]:
    return query.apply(store.list())


class ConsentSnapshotFactor(Protocol):
    """One step of the consent snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentSnapshot, value: float) -> float: ...


@dataclass
class ConsentSnapshotSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ConsentSnapshot, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumConsentSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryConsentSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsentSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConsentSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConsentSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsentSnapshotEngine:
    """Runs the consent snapshot steps in order and keeps a trace of each."""

    steps: list[ConsentSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentSnapshot) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_snapshot_engine() -> ConsentSnapshotEngine:
    return ConsentSnapshotEngine(
        steps=[ConsentSnapshotSchemaVersionOffsetAdjuster(weight=1.37), MinimumConsentSnapshotAdjuster(minimum=13.9), CategoryConsentSnapshotAdjuster(factors={"east": 0.8, "south": 0.82, "retail": 1.32}), TieredConsentSnapshotAdjuster(bounds=[2609.0, 3023.0, 6489.0], rates=[1.07, 0.81, 0.96]), RoundingConsentSnapshotAdjuster(step=0.5)],
        trace=[],
        floor=1.3,
        ceiling=58668.7,
    )


@dataclass
class ConsentSnapshotDesk:
    """Moves consent snapshots through their life cycle and keeps a journal of what it did."""

    store: ConsentSnapshotStore
    validator: ConsentSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ConsentSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent snapshot {code} not found")
        result = self.engine.run(item)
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


def new_consent_snapshot_desk(store: ConsentSnapshotStore, clock: Clock) -> ConsentSnapshotDesk:
    return ConsentSnapshotDesk(
        store=store,
        validator=default_consent_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_snapshot_engine(),
    )


def consent_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_consent_snapshot(score: float) -> str:
    """Names the band a consent snapshot score falls in."""
    if score < 38.6:
        return "watch"
    if score < 47.4:
        return "high"
    return "medium"


def summarize_consent_quotas_for_snapshot(items: list[ConsentQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consent_snapshots_from_quota(items: list[ConsentQuota]) -> list[ConsentSnapshot]:
    out: list[ConsentSnapshot] = []
    for item in items:
        derived = new_consent_snapshot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_consent_snapshot(item: ConsentSnapshot) -> float:
    return consent_rule_weight(7, True)
