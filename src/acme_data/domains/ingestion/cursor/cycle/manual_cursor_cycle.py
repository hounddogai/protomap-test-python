"""Manual cursor cycles: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.schedule.cursor_schedule import CursorSchedule, cursor_schedule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualCursorCycleStatus(StrEnum):
    """Where a manual cursor cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualCursorCycle:
    """One manual cursor cycle, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    segment: str
    attributes: dict[str, str]
    attempts: int
    bytes_scanned: int
    minimum: float
    ratio: float
    status: ManualCursorCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCursorCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualCursorCycleStatus) -> bool:
        match self.status:
            case ManualCursorCycleStatus.DRAFT:
                return next_ == ManualCursorCycleStatus.ACTIVE or next_ == ManualCursorCycleStatus.CLOSED
            case ManualCursorCycleStatus.PENDING:
                match next_:
                    case ManualCursorCycleStatus.CLOSED:
                        return True
                return False
            case ManualCursorCycleStatus.ACTIVE:
                return next_ == ManualCursorCycleStatus.CLOSED
            case ManualCursorCycleStatus.SUSPENDED:
                return next_ == ManualCursorCycleStatus.CLOSED
        return False

    def move_to(self, next_: ManualCursorCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cursor cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual cursor cycle'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.minimum * float(self.bytes_scanned), 2)

    def copy(self) -> ManualCursorCycle:
        return ManualCursorCycle(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            segment=self.segment,
            attributes=self.attributes,
            attempts=self.attempts,
            bytes_scanned=self.bytes_scanned,
            minimum=self.minimum,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_cursor_cycle(code: str, title: str) -> ManualCursorCycle:
    """Starts a manual cursor cycle in status draft."""
    return ManualCursorCycle(
        code=code,
        title=title,
        watermark=0,
        segment="",
        attributes={},
        attempts=0,
        bytes_scanned=0,
        minimum=0.0,
        ratio=0.0,
        status=ManualCursorCycleStatus.DRAFT,
    )


class ManualCursorCycleRule(Protocol):
    """A rule a manual cursor cycle must pass. Check returns its problems, or none."""

    def check(self, item: ManualCursorCycle) -> list[str]: ...


@dataclass
class ManualCursorCycleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualCursorCycle) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCursorCycleCodePrefixRule:
    prefix: str

    def check(self, item: ManualCursorCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCursorCycleCodeLengthRule:
    max_length: int

    def check(self, item: ManualCursorCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorCycleRequiredTitleRule:
    message: str

    def check(self, item: ManualCursorCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorCycleRequiredCodeRule:
    message: str

    def check(self, item: ManualCursorCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorCycleValidator:
    """Runs every rule of a manual cursor cycle."""

    rules: list[ManualCursorCycleRule]

    def validate(self, item: ManualCursorCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCursorCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCursorCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cursor_cycle_validator() -> ManualCursorCycleValidator:
    return ManualCursorCycleValidator(
        rules=[ManualCursorCycleMinimumRangeRule(min=4.3, max=1349.9), ManualCursorCycleCodePrefixRule(prefix="ACM"), ManualCursorCycleCodeLengthRule(max_length=120), ManualCursorCycleRequiredTitleRule(message="manual cursor cycle needs a value"), ManualCursorCycleRequiredCodeRule(message="manual cursor cycle needs a value")],
    )


class ManualCursorCycleStore(Protocol):
    """Keeps manual cursor cycles by code."""

    def find(self, code: str) -> ManualCursorCycle | None: ...

    def save(self, item: ManualCursorCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCursorCycle]: ...


@dataclass
class MemoryManualCursorCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCursorCycle]
    order: list[str]

    def find(self, code: str) -> ManualCursorCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCursorCycle) -> None:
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

    def list(self) -> list[ManualCursorCycle]:
        out: list[ManualCursorCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cursor_cycle_store() -> ManualCursorCycleStore:
    return MemoryManualCursorCycleStore(items={}, order=[])


@dataclass
class CachedManualCursorCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCursorCycleStore
    entries: dict[str, ManualCursorCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCursorCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCursorCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCursorCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCursorCycle]:
        return self.inner.list()


def new_cached_manual_cursor_cycle_store(
    inner: MemoryManualCursorCycleStore,
    ttl: int,
    clock: Clock,
) -> ManualCursorCycleStore:
    return CachedManualCursorCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualCursorCycleQuery:
    """Selects manual cursor cycles. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCursorCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCursorCycle]) -> list[ManualCursorCycle]:
        matched: list[ManualCursorCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cursor_cycles(
    store: ManualCursorCycleStore,
    query: ManualCursorCycleQuery,
) -> list[ManualCursorCycle]:
    return query.apply(store.list())


class ManualCursorCycleModifier(Protocol):
    """One step of the manual cursor cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCursorCycle, value: float) -> float: ...


@dataclass
class TieredManualCursorCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCursorCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualCursorCycleBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ManualCursorCycle, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class SegmentManualCursorCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ManualCursorCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualCursorCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCursorCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualCursorCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCursorCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCursorCycleEngine:
    """Runs the manual cursor cycle steps in order and keeps a trace of each."""

    steps: list[ManualCursorCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualCursorCycle) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ManualCursorCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_cursor_cycle_engine() -> ManualCursorCycleEngine:
    return ManualCursorCycleEngine(
        steps=[TieredManualCursorCycleAdjuster(bounds=[4081.0, 4453.0, 5527.0], rates=[0.8, 1.0, 1.02]), ManualCursorCycleBytesScannedOffsetAdjuster(weight=1.23), SegmentManualCursorCycleAdjuster(factors={"central": 1.24, "east": 1.2}), MinimumManualCursorCycleAdjuster(minimum=29.8), PercentManualCursorCycleAdjuster(percent=-5.4)],
        trace=[],
        floor=4.1,
        ceiling=15574.5,
    )


@dataclass
class ManualCursorCycleDesk:
    """Moves manual cursor cycles through their life cycle and keeps a journal of what it did."""

    store: ManualCursorCycleStore
    validator: ManualCursorCycleValidator
    clock: Clock
    journal: list[str]
    engine: ManualCursorCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cursor cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCursorCycleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cursor cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCursorCycleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual cursor cycle {code} not found")
        result = self.engine.evaluate(item)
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


def new_manual_cursor_cycle_desk(store: ManualCursorCycleStore, clock: Clock) -> ManualCursorCycleDesk:
    return ManualCursorCycleDesk(
        store=store,
        validator=default_manual_cursor_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_cursor_cycle_engine(),
    )


def probe_manual_cursor_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-cursor-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_cursor_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_cursor_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cursor_schedules_for_cycle(items: list[CursorSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_manual_cursor_cycles_from_schedule(items: list[CursorSchedule]) -> list[ManualCursorCycle]:
    out: list[ManualCursorCycle] = []
    for item in items:
        derived = new_manual_cursor_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_manual_cursor_cycle(item: ManualCursorCycle) -> str:
    return cursor_schedule_bucket(item.adjusted_total())
