"""Rolling connector cycles: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.ledger.cursor_ledger import normalize_cursor_ledger_code
from acme_data.domains.ingestion.cursor.ledger.cursor_request import CursorRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingConnectorCycleStatus(StrEnum):
    """Where a rolling connector cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingConnectorCycle:
    """One rolling connector cycle, with what the planners need to act on it."""

    code: str
    name: str
    source: str
    tags: list[str]
    category: str
    row_count: int
    created_at: int
    model_id: str
    cost: float
    checksum: str
    approved: bool
    status: RollingConnectorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConnectorCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingConnectorCycleStatus) -> bool:
        match self.status:
            case RollingConnectorCycleStatus.NEW:
                return next_ == RollingConnectorCycleStatus.RUNNING or next_ == RollingConnectorCycleStatus.FAILED
            case RollingConnectorCycleStatus.QUEUED:
                match next_:
                    case RollingConnectorCycleStatus.FAILED:
                        return True
                return False
            case RollingConnectorCycleStatus.RUNNING:
                match next_:
                    case RollingConnectorCycleStatus.DONE | RollingConnectorCycleStatus.FAILED:
                        return True
                return False
            case RollingConnectorCycleStatus.DONE:
                match next_:
                    case RollingConnectorCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConnectorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling connector cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) - float(self.created_at), 2)

    def copy(self) -> RollingConnectorCycle:
        return RollingConnectorCycle(
            code=self.code,
            name=self.name,
            source=self.source,
            tags=self.tags,
            category=self.category,
            row_count=self.row_count,
            created_at=self.created_at,
            model_id=self.model_id,
            cost=self.cost,
            checksum=self.checksum,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_connector_cycle(code: str, name: str) -> RollingConnectorCycle:
    """Starts a rolling connector cycle in status new."""
    return RollingConnectorCycle(
        code=code,
        name=name,
        source="",
        tags=[],
        category="",
        row_count=0,
        created_at=0,
        model_id="",
        cost=0.0,
        checksum="",
        approved=False,
        status=RollingConnectorCycleStatus.NEW,
    )


class RollingConnectorCycleRule(Protocol):
    """A rule a rolling connector cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollingConnectorCycle) -> list[str]: ...


@dataclass
class RollingConnectorCycleCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingConnectorCycle) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConnectorCycleRequiredCodeRule:
    message: str

    def check(self, item: RollingConnectorCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConnectorCycleNameLengthRule:
    max_length: int

    def check(self, item: RollingConnectorCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConnectorCycleValidator:
    """Runs every rule of a rolling connector cycle."""

    rules: list[RollingConnectorCycleRule]

    def validate(self, item: RollingConnectorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingConnectorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConnectorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_connector_cycle_validator() -> RollingConnectorCycleValidator:
    return RollingConnectorCycleValidator(
        rules=[RollingConnectorCycleCostRangeRule(min=5.8, max=4031.2), RollingConnectorCycleRequiredCodeRule(message="rolling connector cycle needs this field"), RollingConnectorCycleNameLengthRule(max_length=16)],
    )


class RollingConnectorCycleStore(Protocol):
    """Keeps rolling connector cycles by code."""

    def find(self, code: str) -> RollingConnectorCycle | None: ...

    def save(self, item: RollingConnectorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConnectorCycle]: ...


@dataclass
class MemoryRollingConnectorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConnectorCycle]
    order: list[str]

    def find(self, code: str) -> RollingConnectorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConnectorCycle) -> None:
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

    def list(self) -> list[RollingConnectorCycle]:
        out: list[RollingConnectorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_connector_cycle_store() -> RollingConnectorCycleStore:
    return MemoryRollingConnectorCycleStore(items={}, order=[])


@dataclass
class CachedRollingConnectorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConnectorCycleStore
    entries: dict[str, RollingConnectorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConnectorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConnectorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConnectorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConnectorCycle]:
        return self.inner.list()


def new_cached_rolling_connector_cycle_store(
    inner: MemoryRollingConnectorCycleStore,
    ttl: int,
    clock: Clock,
) -> RollingConnectorCycleStore:
    return CachedRollingConnectorCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConnectorCycleQuery:
    """Selects rolling connector cycles. Empty fields match all."""

    source: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConnectorCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConnectorCycle]) -> list[RollingConnectorCycle]:
        matched: list[RollingConnectorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_connector_cycles(
    store: RollingConnectorCycleStore,
    query: RollingConnectorCycleQuery,
) -> list[RollingConnectorCycle]:
    return query.apply(store.list())


class RollingConnectorCycleStep(Protocol):
    """One step of the rolling connector cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConnectorCycle, value: float) -> float: ...


@dataclass
class RollingConnectorCycleRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: RollingConnectorCycle, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapRollingConnectorCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingConnectorCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingConnectorCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingConnectorCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingConnectorCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingConnectorCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingConnectorCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingConnectorCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingConnectorCycleEngine:
    """Runs the rolling connector cycle steps in order and keeps a trace of each."""

    steps: list[RollingConnectorCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingConnectorCycle) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingConnectorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_connector_cycle_engine() -> RollingConnectorCycleEngine:
    return RollingConnectorCycleEngine(
        steps=[RollingConnectorCycleRowCountOffsetAdjuster(weight=1.57), CapRollingConnectorCycleAdjuster(cap=9649.0), RoundingRollingConnectorCycleAdjuster(step=0.25), TieredRollingConnectorCycleAdjuster(bounds=[270.0, 2895.0], rates=[1.15, 0.83]), PercentRollingConnectorCycleAdjuster(percent=-4.7)],
        trace=[],
        floor=3.5,
        ceiling=69266.6,
    )


@dataclass
class RollingConnectorCycleWorkflow:
    """Moves rolling connector cycles through their life cycle and keeps a journal of what it did."""

    store: RollingConnectorCycleStore
    validator: RollingConnectorCycleValidator
    clock: Clock
    journal: list[str]
    engine: RollingConnectorCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling connector cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConnectorCycleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling connector cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConnectorCycleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling connector cycle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_connector_cycle_workflow(
    store: RollingConnectorCycleStore,
    clock: Clock,
) -> RollingConnectorCycleWorkflow:
    return RollingConnectorCycleWorkflow(
        store=store,
        validator=default_rolling_connector_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_connector_cycle_engine(),
    )


def classify_rolling_connector_cycle(score: float) -> str:
    """Names the band a rolling connector cycle score falls in."""
    if score < 43.3:
        return "medium"
    if score < 89.5:
        return "critical"
    return "elevated"


def probe_rolling_connector_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-connector-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_connector_cycle_code(code: str) -> str:
    """Puts a rolling connector cycle code in its canonical RCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCC-"):
        return clean
    return f"RCC-{clean.replace(' ', '-')}"


def summarize_cursor_requests_for_cycle(items: list[CursorRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_rolling_connector_cycles_from_request(items: list[CursorRequest]) -> list[RollingConnectorCycle]:
    out: list[RollingConnectorCycle] = []
    for item in items:
        derived = new_rolling_connector_cycle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_rolling_connector_cycle(item: RollingConnectorCycle) -> str:
    return normalize_cursor_ledger_code(item.code)
