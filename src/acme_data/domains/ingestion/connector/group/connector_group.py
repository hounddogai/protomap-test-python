"""Connector groups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorGroupStatus(StrEnum):
    """Where a connector group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConnectorGroup:
    """A connector group. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    source: str
    priority: int
    region: str
    dataset_id: str
    job_id: str
    window_days: int
    attempts: int
    amount: float
    status: ConnectorGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConnectorGroupStatus) -> bool:
        match self.status:
            case ConnectorGroupStatus.PLANNED:
                match next_:
                    case ConnectorGroupStatus.IN_PROGRESS:
                        return True
                return False
            case ConnectorGroupStatus.SCHEDULED:
                match next_:
                    case ConnectorGroupStatus.COMPLETED | ConnectorGroupStatus.CANCELLED:
                        return True
                return False
            case ConnectorGroupStatus.IN_PROGRESS:
                return next_ == ConnectorGroupStatus.CANCELLED
            case ConnectorGroupStatus.COMPLETED:
                return next_ == ConnectorGroupStatus.CANCELLED
        return False

    def move_to(self, next_: ConnectorGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'connector group'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.accuracy - self.amount, 2)

    def copy(self) -> ConnectorGroup:
        return ConnectorGroup(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            source=self.source,
            priority=self.priority,
            region=self.region,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            window_days=self.window_days,
            attempts=self.attempts,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_connector_group(code: str, name: str) -> ConnectorGroup:
    """Starts a connector group in status planned."""
    return ConnectorGroup(
        code=code,
        name=name,
        accuracy=0.0,
        source="",
        priority=0,
        region="",
        dataset_id="",
        job_id="",
        window_days=0,
        attempts=0,
        amount=0.0,
        status=ConnectorGroupStatus.PLANNED,
    )


class ConnectorGroupRule(Protocol):
    """A rule a connector group must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorGroup) -> list[str]: ...


@dataclass
class ConnectorGroupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorGroup) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ConnectorGroupAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorGroup) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ConnectorGroupRequiredNameRule:
    message: str

    def check(self, item: ConnectorGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorGroupRequiredSourceRule:
    message: str

    def check(self, item: ConnectorGroup) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorGroupValidator:
    """Runs every rule of a connector group."""

    rules: list[ConnectorGroupRule]

    def validate(self, item: ConnectorGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_group_validator() -> ConnectorGroupValidator:
    return ConnectorGroupValidator(
        rules=[ConnectorGroupAttemptsRangeRule(min=32, max=255), ConnectorGroupAccuracyRangeRule(min=2.8, max=4880.0), ConnectorGroupRequiredNameRule(message="connector group needs this field"), ConnectorGroupRequiredSourceRule(message="connector group needs an entry")],
    )


class ConnectorGroupStore(Protocol):
    """Keeps connector groups by code."""

    def find(self, code: str) -> ConnectorGroup | None: ...

    def save(self, item: ConnectorGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorGroup]: ...


@dataclass
class MemoryConnectorGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorGroup]
    order: list[str]

    def find(self, code: str) -> ConnectorGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorGroup) -> None:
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

    def list(self) -> list[ConnectorGroup]:
        out: list[ConnectorGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_group_store() -> ConnectorGroupStore:
    return MemoryConnectorGroupStore(items={}, order=[])


@dataclass
class CachedConnectorGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorGroupStore
    entries: dict[str, ConnectorGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorGroup]:
        return self.inner.list()


def new_cached_connector_group_store(
    inner: MemoryConnectorGroupStore,
    ttl: int,
    clock: Clock,
) -> ConnectorGroupStore:
    return CachedConnectorGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorGroupQuery:
    """Selects connector groups. Empty fields match all."""

    source: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorGroup]) -> list[ConnectorGroup]:
        matched: list[ConnectorGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_groups(store: ConnectorGroupStore, query: ConnectorGroupQuery) -> list[ConnectorGroup]:
    return query.apply(store.list())


class ConnectorGroupStep(Protocol):
    """One step of the connector group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorGroup, value: float) -> float: ...


@dataclass
class RoundingConnectorGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConnectorGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceConnectorGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ConnectorGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConnectorGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConnectorGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorGroupEngine:
    """Runs the connector group steps in order and keeps a trace of each."""

    steps: list[ConnectorGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorGroup) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ConnectorGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_group_engine(flags: Registry) -> ConnectorGroupEngine:
    return ConnectorGroupEngine(
        steps=[RoundingConnectorGroupAdjuster(step=5.0), FlaggedConnectorGroupAdjuster(flags=flags, flag="connector-group-lenient", percent=-3.0), SourceConnectorGroupAdjuster(factors={"west": 1.08, "south": 1.11}), CapConnectorGroupAdjuster(cap=25370.0), MinimumConnectorGroupAdjuster(minimum=49.0)],
        trace=[],
        floor=4.0,
        ceiling=32377.2,
    )


@dataclass
class ConnectorGroupManager:
    """Moves connector groups through their life cycle and keeps a journal of what it did."""

    store: ConnectorGroupStore
    validator: ConnectorGroupValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_connector_group_manager(store: ConnectorGroupStore, clock: Clock, flags: Registry) -> ConnectorGroupManager:
    return ConnectorGroupManager(
        store=store,
        validator=default_connector_group_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_group_engine(flags),
    )


def normalize_connector_group_code(code: str) -> str:
    """Puts a connector group code in its canonical CG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CG-"):
        return clean
    return f"CG-{clean.replace(' ', '-')}"


def probe_connector_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_connector_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
