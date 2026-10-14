"""Incident rollups: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.draft.check_run_notice import check_run_notice_weight
from acme_data.domains.quality.check_run.draft.check_run_plan import CheckRunPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IncidentRollupStatus(StrEnum):
    """Where a incident rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentRollup:
    """A incident rollup. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    watermark: int
    partition: str
    ceiling: float
    model_id: str
    sequence: int
    capacity: int
    expires_at: int
    status: IncidentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentRollupStatus) -> bool:
        match self.status:
            case IncidentRollupStatus.CREATED:
                match next_:
                    case IncidentRollupStatus.VALIDATED | IncidentRollupStatus.RETIRED:
                        return True
                return False
            case IncidentRollupStatus.VALIDATED:
                match next_:
                    case IncidentRollupStatus.PUBLISHED:
                        return True
                return False
            case IncidentRollupStatus.PUBLISHED:
                return next_ == IncidentRollupStatus.RETIRED
        return False

    def move_to(self, next_: IncidentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'incident rollup'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.sequence) * self.ceiling, 2)

    def copy(self) -> IncidentRollup:
        return IncidentRollup(
            code=self.code,
            title=self.title,
            archived=self.archived,
            watermark=self.watermark,
            partition=self.partition,
            ceiling=self.ceiling,
            model_id=self.model_id,
            sequence=self.sequence,
            capacity=self.capacity,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_rollup(code: str, title: str) -> IncidentRollup:
    """Starts a incident rollup in status created."""
    return IncidentRollup(
        code=code,
        title=title,
        archived=False,
        watermark=0,
        partition="",
        ceiling=0.0,
        model_id="",
        sequence=0,
        capacity=0,
        expires_at=0,
        status=IncidentRollupStatus.CREATED,
    )


class IncidentRollupRule(Protocol):
    """A rule a incident rollup must pass. Check returns its problems, or none."""

    def check(self, item: IncidentRollup) -> list[str]: ...


@dataclass
class IncidentRollupTitleLengthRule:
    max_length: int

    def check(self, item: IncidentRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentRollupAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: IncidentRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is inconsistent"]
        return []


@dataclass
class IncidentRollupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: IncidentRollup) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentRollupPartitionLengthRule:
    max_length: int

    def check(self, item: IncidentRollup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentRollupValidator:
    """Runs every rule of a incident rollup."""

    rules: list[IncidentRollupRule]

    def validate(self, item: IncidentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_rollup_validator() -> IncidentRollupValidator:
    return IncidentRollupValidator(
        rules=[IncidentRollupTitleLengthRule(max_length=86400), IncidentRollupAllowedPartitionRule(allowed=["capped", "pending", "batched"]), IncidentRollupSequenceRangeRule(min=120, max=255), IncidentRollupPartitionLengthRule(max_length=64)],
    )


class IncidentRollupStore(Protocol):
    """Keeps incident rollups by code."""

    def find(self, code: str) -> IncidentRollup | None: ...

    def save(self, item: IncidentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentRollup]: ...


@dataclass
class MemoryIncidentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentRollup]
    order: list[str]

    def find(self, code: str) -> IncidentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentRollup) -> None:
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

    def list(self) -> list[IncidentRollup]:
        out: list[IncidentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_rollup_store() -> IncidentRollupStore:
    return MemoryIncidentRollupStore(items={}, order=[])


@dataclass
class CachedIncidentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentRollupStore
    entries: dict[str, IncidentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentRollup]:
        return self.inner.list()


def new_cached_incident_rollup_store(
    inner: MemoryIncidentRollupStore,
    ttl: int,
    clock: Clock,
) -> IncidentRollupStore:
    return CachedIncidentRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentRollupQuery:
    """Selects incident rollups. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentRollup]) -> list[IncidentRollup]:
        matched: list[IncidentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_rollups(store: IncidentRollupStore, query: IncidentRollupQuery) -> list[IncidentRollup]:
    return query.apply(store.list())


class IncidentRollupFactor(Protocol):
    """One step of the incident rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentRollup, value: float) -> float: ...


@dataclass
class FlaggedIncidentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleIncidentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IncidentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingIncidentRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IncidentRollupCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: IncidentRollup, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class PercentIncidentRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentRollupEngine:
    """Runs the incident rollup steps in order and keeps a trace of each."""

    steps: list[IncidentRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentRollup) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[IncidentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_rollup_engine(flags: Registry) -> IncidentRollupEngine:
    return IncidentRollupEngine(
        steps=[FlaggedIncidentRollupAdjuster(flags=flags, flag="incident-rollup-manual", percent=1.6), TitleIncidentRollupAdjuster(factors={"north": 0.73, "central": 1.13}), RoundingIncidentRollupAdjuster(step=1.0), IncidentRollupCeilingOffsetAdjuster(weight=0.16), PercentIncidentRollupAdjuster(percent=-3.0)],
        trace=[],
        floor=2.8,
        ceiling=35848.8,
    )


@dataclass
class IncidentRollupDesk:
    """Moves incident rollups through their life cycle and keeps a journal of what it did."""

    store: IncidentRollupStore
    validator: IncidentRollupValidator
    clock: Clock
    journal: list[str]
    engine: IncidentRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident rollup {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_incident_rollup_desk(store: IncidentRollupStore, clock: Clock, flags: Registry) -> IncidentRollupDesk:
    return IncidentRollupDesk(
        store=store,
        validator=default_incident_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_rollup_engine(flags),
    )


def incident_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def incident_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_incident_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def incident_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60106.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60106.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_check_run_plans_for_rollup(items: list[CheckRunPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_incident_rollups_from_plan(items: list[CheckRunPlan]) -> list[IncidentRollup]:
    out: list[IncidentRollup] = []
    for item in items:
        derived = new_incident_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_incident_rollup(item: IncidentRollup) -> float:
    return check_run_notice_weight(9, True)
