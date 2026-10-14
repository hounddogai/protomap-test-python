"""Connector schedules: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.adjustment.connector_adjustment import ConnectorAdjustment
from acme_data.domains.ingestion.connector.adjustment.regional_connector_quota import (
    normalize_regional_connector_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorScheduleStatus(StrEnum):
    """Where a connector schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorSchedule:
    """A connector schedule. Its code is unique within a tenant."""

    code: str
    name: str
    attributes: dict[str, str]
    drift: float
    archived: bool
    freshness_hours: int
    status: ConnectorScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorScheduleStatus) -> bool:
        match self.status:
            case ConnectorScheduleStatus.NEW:
                match next_:
                    case ConnectorScheduleStatus.DONE:
                        return True
                return False
            case ConnectorScheduleStatus.QUEUED:
                match next_:
                    case ConnectorScheduleStatus.DONE:
                        return True
                return False
            case ConnectorScheduleStatus.RUNNING:
                return next_ == ConnectorScheduleStatus.FAILED
            case ConnectorScheduleStatus.DONE:
                match next_:
                    case ConnectorScheduleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'connector schedule'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.freshness_hours) - self.drift, 2)

    def copy(self) -> ConnectorSchedule:
        return ConnectorSchedule(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            drift=self.drift,
            archived=self.archived,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_schedule(code: str, name: str) -> ConnectorSchedule:
    """Starts a connector schedule in status new."""
    return ConnectorSchedule(
        code=code,
        name=name,
        attributes={},
        drift=0.0,
        archived=False,
        freshness_hours=0,
        status=ConnectorScheduleStatus.NEW,
    )


class ConnectorScheduleRule(Protocol):
    """A rule a connector schedule must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorSchedule) -> list[str]: ...


@dataclass
class ConnectorScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorScheduleDriftRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorSchedule) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ConnectorScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorScheduleRequiredCodeRule:
    message: str

    def check(self, item: ConnectorSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorScheduleValidator:
    """Runs every rule of a connector schedule."""

    rules: list[ConnectorScheduleRule]

    def validate(self, item: ConnectorSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_schedule_validator() -> ConnectorScheduleValidator:
    return ConnectorScheduleValidator(
        rules=[ConnectorScheduleCodePrefixRule(prefix="REF"), ConnectorScheduleDriftRangeRule(min=5.8, max=961.0), ConnectorScheduleCodeLengthRule(max_length=1000), ConnectorScheduleRequiredCodeRule(message="connector schedule needs an entry")],
    )


class ConnectorScheduleStore(Protocol):
    """Keeps connector schedules by code."""

    def find(self, code: str) -> ConnectorSchedule | None: ...

    def save(self, item: ConnectorSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorSchedule]: ...


@dataclass
class MemoryConnectorScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorSchedule]
    order: list[str]

    def find(self, code: str) -> ConnectorSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorSchedule) -> None:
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

    def list(self) -> list[ConnectorSchedule]:
        out: list[ConnectorSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_schedule_store() -> ConnectorScheduleStore:
    return MemoryConnectorScheduleStore(items={}, order=[])


@dataclass
class CachedConnectorScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorScheduleStore
    entries: dict[str, ConnectorSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorSchedule]:
        return self.inner.list()


def new_cached_connector_schedule_store(
    inner: MemoryConnectorScheduleStore,
    ttl: int,
    clock: Clock,
) -> ConnectorScheduleStore:
    return CachedConnectorScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorScheduleQuery:
    """Selects connector schedules. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorSchedule]) -> list[ConnectorSchedule]:
        matched: list[ConnectorSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_schedules(
    store: ConnectorScheduleStore,
    query: ConnectorScheduleQuery,
) -> list[ConnectorSchedule]:
    return query.apply(store.list())


class ConnectorScheduleModifier(Protocol):
    """One step of the connector schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorSchedule, value: float) -> float: ...


@dataclass
class TieredConnectorScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentConnectorScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConnectorScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConnectorScheduleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ConnectorSchedule, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class ConnectorScheduleEngine:
    """Runs the connector schedule steps in order and keeps a trace of each."""

    steps: list[ConnectorScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConnectorSchedule) -> float:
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

    def evaluate_all(self, items: list[ConnectorSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_connector_schedule_engine() -> ConnectorScheduleEngine:
    return ConnectorScheduleEngine(
        steps=[TieredConnectorScheduleAdjuster(bounds=[2490.0, 6634.0, 7417.0, 7984.0], rates=[0.87, 0.88, 1.16, 0.91]), PercentConnectorScheduleAdjuster(percent=11.5), RoundingConnectorScheduleAdjuster(step=1.0), ConnectorScheduleDriftOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=1.6,
        ceiling=18736.2,
    )


@dataclass
class ConnectorScheduleManager:
    """Moves connector schedules through their life cycle and keeps a journal of what it did."""

    store: ConnectorScheduleStore
    validator: ConnectorScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorScheduleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorScheduleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector schedule {code} not found")
        result = self.engine.compute(item)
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


def new_connector_schedule_manager(store: ConnectorScheduleStore, clock: Clock) -> ConnectorScheduleManager:
    return ConnectorScheduleManager(
        store=store,
        validator=default_connector_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_schedule_engine(),
    )


def probe_connector_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_connector_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25897.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25897.0:
            break
        spent += amount
        accepted += 1
    return accepted


def connector_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_connector_adjustments_for_schedule(items: list[ConnectorAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_connector_schedules_from_adjustment(items: list[ConnectorAdjustment]) -> list[ConnectorSchedule]:
    out: list[ConnectorSchedule] = []
    for item in items:
        derived = new_connector_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_connector_schedule(item: ConnectorSchedule) -> str:
    return normalize_regional_connector_quota_code(item.code)
