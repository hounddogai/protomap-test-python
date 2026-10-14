"""Pending cursor cycles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingCursorCycleStatus(StrEnum):
    """Where a pending cursor cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingCursorCycle:
    """One pending cursor cycle, with what the planners need to act on it."""

    code: str
    label: str
    priority: int
    batch_size: int
    unit: str
    floor_value: float
    limit: int
    attributes: dict[str, str]
    status: PendingCursorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCursorCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingCursorCycleStatus) -> bool:
        match self.status:
            case PendingCursorCycleStatus.REQUESTED:
                return next_ == PendingCursorCycleStatus.REVOKED or next_ == PendingCursorCycleStatus.EXPIRED
            case PendingCursorCycleStatus.GRANTED:
                match next_:
                    case PendingCursorCycleStatus.REVOKED | PendingCursorCycleStatus.EXPIRED:
                        return True
                return False
            case PendingCursorCycleStatus.REVOKED:
                return next_ == PendingCursorCycleStatus.EXPIRED
        return False

    def move_to(self, next_: PendingCursorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cursor cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending cursor cycle'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) + float(self.limit), 2)

    def copy(self) -> PendingCursorCycle:
        return PendingCursorCycle(
            code=self.code,
            label=self.label,
            priority=self.priority,
            batch_size=self.batch_size,
            unit=self.unit,
            floor_value=self.floor_value,
            limit=self.limit,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_cursor_cycle(code: str, label: str) -> PendingCursorCycle:
    """Starts a pending cursor cycle in status requested."""
    return PendingCursorCycle(
        code=code,
        label=label,
        priority=0,
        batch_size=0,
        unit="",
        floor_value=0.0,
        limit=0,
        attributes={},
        status=PendingCursorCycleStatus.REQUESTED,
    )


class PendingCursorCycleRule(Protocol):
    """A rule a pending cursor cycle must pass. Check returns its problems, or none."""

    def check(self, item: PendingCursorCycle) -> list[str]: ...


@dataclass
class PendingCursorCycleLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingCursorCycle) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCursorCycleCodePrefixRule:
    prefix: str

    def check(self, item: PendingCursorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingCursorCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingCursorCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class PendingCursorCycleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingCursorCycle) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCursorCycleRequiredLabelRule:
    message: str

    def check(self, item: PendingCursorCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCursorCycleValidator:
    """Runs every rule of a pending cursor cycle."""

    rules: list[PendingCursorCycleRule]

    def validate(self, item: PendingCursorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCursorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCursorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cursor_cycle_validator() -> PendingCursorCycleValidator:
    return PendingCursorCycleValidator(
        rules=[PendingCursorCycleLimitRangeRule(min=16, max=64), PendingCursorCycleCodePrefixRule(prefix="X"), PendingCursorCycleAllowedCodeRule(allowed=["tiered", "regional", "global"]), PendingCursorCycleBatchSizeRangeRule(min=1000, max=3600), PendingCursorCycleRequiredLabelRule(message="pending cursor cycle needs this field")],
    )


class PendingCursorCycleStore(Protocol):
    """Keeps pending cursor cycles by code."""

    def find(self, code: str) -> PendingCursorCycle | None: ...

    def save(self, item: PendingCursorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCursorCycle]: ...


@dataclass
class MemoryPendingCursorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCursorCycle]
    order: list[str]

    def find(self, code: str) -> PendingCursorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCursorCycle) -> None:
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

    def list(self) -> list[PendingCursorCycle]:
        out: list[PendingCursorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cursor_cycle_store() -> PendingCursorCycleStore:
    return MemoryPendingCursorCycleStore(items={}, order=[])


@dataclass
class CachedPendingCursorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCursorCycleStore
    entries: dict[str, PendingCursorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCursorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCursorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCursorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCursorCycle]:
        return self.inner.list()


def new_cached_pending_cursor_cycle_store(
    inner: MemoryPendingCursorCycleStore,
    ttl: int,
    clock: Clock,
) -> PendingCursorCycleStore:
    return CachedPendingCursorCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCursorCycleQuery:
    """Selects pending cursor cycles. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCursorCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCursorCycle]) -> list[PendingCursorCycle]:
        matched: list[PendingCursorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cursor_cycles(
    store: PendingCursorCycleStore,
    query: PendingCursorCycleQuery,
) -> list[PendingCursorCycle]:
    return query.apply(store.list())


class PendingCursorCycleAdjuster(Protocol):
    """One step of the pending cursor cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCursorCycle, value: float) -> float: ...


@dataclass
class UnitPendingCursorCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingCursorCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingCursorCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCursorCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCursorCyclePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: PendingCursorCycle, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PendingCursorCycleEngine:
    """Runs the pending cursor cycle steps in order and keeps a trace of each."""

    steps: list[PendingCursorCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingCursorCycle) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[PendingCursorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_cursor_cycle_engine(flags: Registry) -> PendingCursorCycleEngine:
    return PendingCursorCycleEngine(
        steps=[UnitPendingCursorCycleAdjuster(factors={"west": 0.86}), FlaggedPendingCursorCycleAdjuster(flags=flags, flag="pending-cursor-cycle-legacy", percent=-0.9), PendingCursorCyclePriorityOffsetAdjuster(weight=1.2)],
        trace=[],
        floor=0.1,
        ceiling=96318.9,
    )


@dataclass
class PendingCursorCycleDesk:
    """Moves pending cursor cycles through their life cycle and keeps a journal of what it did."""

    store: PendingCursorCycleStore
    validator: PendingCursorCycleValidator
    clock: Clock
    journal: list[str]
    engine: PendingCursorCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCursorCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCursorCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor cycle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_pending_cursor_cycle_desk(
    store: PendingCursorCycleStore,
    clock: Clock,
    flags: Registry,
) -> PendingCursorCycleDesk:
    return PendingCursorCycleDesk(
        store=store,
        validator=default_pending_cursor_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_cursor_cycle_engine(flags),
    )


def probe_pending_cursor_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-cursor-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_cursor_cycle(score: float) -> str:
    """Names the band a pending cursor cycle score falls in."""
    if score < 27.3:
        return "minimal"
    if score < 32.0:
        return "high"
    if score < 44.9:
        return "critical"
    if score < 49.8:
        return "medium"
    return "ok"
