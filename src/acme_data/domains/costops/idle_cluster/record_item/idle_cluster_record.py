"""Idle cluster records: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.quota.storage_tier_milestone import (
    StorageTierMilestone,
    storage_tier_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterRecordStatus(StrEnum):
    """Where a idle cluster record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IdleClusterRecord:
    """One idle cluster record, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    batch_size: int
    starts_at: int
    model_id: str
    null_ratio: float
    created_at: int
    unit: str
    status: IdleClusterRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterRecordStatus) -> bool:
        match self.status:
            case IdleClusterRecordStatus.IDLE:
                return next_ == IdleClusterRecordStatus.WARMING or next_ == IdleClusterRecordStatus.STOPPED
            case IdleClusterRecordStatus.WARMING:
                return next_ == IdleClusterRecordStatus.READY
            case IdleClusterRecordStatus.READY:
                match next_:
                    case IdleClusterRecordStatus.DRAINING:
                        return True
                return False
            case IdleClusterRecordStatus.DRAINING:
                return next_ == IdleClusterRecordStatus.STOPPED
        return False

    def move_to(self, next_: IdleClusterRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'idle cluster record'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.created_at) + float(self.schema_version), 2)

    def copy(self) -> IdleClusterRecord:
        return IdleClusterRecord(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            batch_size=self.batch_size,
            starts_at=self.starts_at,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_idle_cluster_record(code: str, label: str) -> IdleClusterRecord:
    """Starts a idle cluster record in status idle."""
    return IdleClusterRecord(
        code=code,
        label=label,
        schema_version=0,
        batch_size=0,
        starts_at=0,
        model_id="",
        null_ratio=0.0,
        created_at=0,
        unit="",
        status=IdleClusterRecordStatus.IDLE,
    )


class IdleClusterRecordRule(Protocol):
    """A rule a idle cluster record must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterRecord) -> list[str]: ...


@dataclass
class IdleClusterRecordStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterRecord) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterRecordModelIdLengthRule:
    max_length: int

    def check(self, item: IdleClusterRecord) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterRecordRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterRecordAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: IdleClusterRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is stale"]
        return []


@dataclass
class IdleClusterRecordValidator:
    """Runs every rule of a idle cluster record."""

    rules: list[IdleClusterRecordRule]

    def validate(self, item: IdleClusterRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_record_validator() -> IdleClusterRecordValidator:
    return IdleClusterRecordValidator(
        rules=[IdleClusterRecordStartsAtRangeRule(min=64, max=120), IdleClusterRecordModelIdLengthRule(max_length=1000), IdleClusterRecordRequiredLabelRule(message="idle cluster record needs this field"), IdleClusterRecordAllowedModelIdRule(allowed=["adaptive", "fallback", "strict"])],
    )


class IdleClusterRecordStore(Protocol):
    """Keeps idle cluster records by code."""

    def find(self, code: str) -> IdleClusterRecord | None: ...

    def save(self, item: IdleClusterRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterRecord]: ...


@dataclass
class MemoryIdleClusterRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterRecord]
    order: list[str]

    def find(self, code: str) -> IdleClusterRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterRecord) -> None:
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

    def list(self) -> list[IdleClusterRecord]:
        out: list[IdleClusterRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_record_store() -> IdleClusterRecordStore:
    return MemoryIdleClusterRecordStore(items={}, order=[])


@dataclass
class CachedIdleClusterRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterRecordStore
    entries: dict[str, IdleClusterRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterRecord]:
        return self.inner.list()


def new_cached_idle_cluster_record_store(
    inner: MemoryIdleClusterRecordStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterRecordStore:
    return CachedIdleClusterRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterRecordQuery:
    """Selects idle cluster records. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterRecord]) -> list[IdleClusterRecord]:
        matched: list[IdleClusterRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_records(
    store: IdleClusterRecordStore,
    query: IdleClusterRecordQuery,
) -> list[IdleClusterRecord]:
    return query.apply(store.list())


class IdleClusterRecordFactor(Protocol):
    """One step of the idle cluster record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterRecord, value: float) -> float: ...


@dataclass
class MinimumIdleClusterRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitIdleClusterRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: IdleClusterRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedIdleClusterRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IdleClusterRecordEngine:
    """Runs the idle cluster record steps in order and keeps a trace of each."""

    steps: list[IdleClusterRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterRecord) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[IdleClusterRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_record_engine(flags: Registry) -> IdleClusterRecordEngine:
    return IdleClusterRecordEngine(
        steps=[MinimumIdleClusterRecordAdjuster(minimum=15.5), UnitIdleClusterRecordAdjuster(factors={"online": 0.75, "central": 0.94, "north": 0.93}), FlaggedIdleClusterRecordAdjuster(flags=flags, flag="idle-cluster-record-legacy", percent=-3.5)],
        trace=[],
        floor=0.5,
        ceiling=56604.3,
    )


@dataclass
class IdleClusterRecordReport:
    """Totals of idle cluster records by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_idle_cluster_record_report(
    title: str,
    items: list[IdleClusterRecord],
    clock: Clock,
) -> IdleClusterRecordReport:
    groups: dict[str, list[IdleClusterRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return IdleClusterRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterRecordCoordinator:
    """Moves idle cluster records through their life cycle and keeps a journal of what it did."""

    store: IdleClusterRecordStore
    validator: IdleClusterRecordValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster record {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_idle_cluster_record_coordinator(
    store: IdleClusterRecordStore,
    clock: Clock,
    flags: Registry,
) -> IdleClusterRecordCoordinator:
    return IdleClusterRecordCoordinator(
        store=store,
        validator=default_idle_cluster_record_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_record_engine(flags),
    )


def idle_cluster_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def idle_cluster_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def idle_cluster_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93283.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93283.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_idle_cluster_record_code(code: str) -> str:
    """Puts a idle cluster record code in its canonical ICR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICR-"):
        return clean
    return f"ICR-{clean.replace(' ', '-')}"


def summarize_storage_tier_milestones_for_record(items: list[StorageTierMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_idle_cluster_records_from_milestone(items: list[StorageTierMilestone]) -> list[IdleClusterRecord]:
    out: list[IdleClusterRecord] = []
    for item in items:
        derived = new_idle_cluster_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_idle_cluster_record(item: IdleClusterRecord) -> str:
    return storage_tier_milestone_bucket(item.projected_load())
