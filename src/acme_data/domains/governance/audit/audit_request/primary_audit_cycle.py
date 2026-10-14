"""Primary audit cycles: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryAuditCycleStatus(StrEnum):
    """Where a primary audit cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryAuditCycle:
    """A primary audit cycle. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    quantity: int
    starts_at: int
    floor_value: float
    minimum: float
    status: PrimaryAuditCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAuditCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAuditCycleStatus) -> bool:
        match self.status:
            case PrimaryAuditCycleStatus.IDLE:
                match next_:
                    case PrimaryAuditCycleStatus.DRAINING | PrimaryAuditCycleStatus.STOPPED:
                        return True
                return False
            case PrimaryAuditCycleStatus.WARMING:
                return next_ == PrimaryAuditCycleStatus.READY or next_ == PrimaryAuditCycleStatus.STOPPED
            case PrimaryAuditCycleStatus.READY:
                match next_:
                    case PrimaryAuditCycleStatus.DRAINING | PrimaryAuditCycleStatus.STOPPED:
                        return True
                return False
            case PrimaryAuditCycleStatus.DRAINING:
                return next_ == PrimaryAuditCycleStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryAuditCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary audit cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary audit cycle'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.starts_at) - self.floor_value, 2)

    def copy(self) -> PrimaryAuditCycle:
        return PrimaryAuditCycle(
            code=self.code,
            label=self.label,
            segment=self.segment,
            quantity=self.quantity,
            starts_at=self.starts_at,
            floor_value=self.floor_value,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_audit_cycle(code: str, label: str) -> PrimaryAuditCycle:
    """Starts a primary audit cycle in status idle."""
    return PrimaryAuditCycle(
        code=code,
        label=label,
        segment="",
        quantity=0,
        starts_at=0,
        floor_value=0.0,
        minimum=0.0,
        status=PrimaryAuditCycleStatus.IDLE,
    )


class PrimaryAuditCycleRule(Protocol):
    """A rule a primary audit cycle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAuditCycle) -> list[str]: ...


@dataclass
class PrimaryAuditCycleRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryAuditCycle) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditCycleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryAuditCycle) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAuditCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryAuditCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class PrimaryAuditCycleCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAuditCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAuditCycleValidator:
    """Runs every rule of a primary audit cycle."""

    rules: list[PrimaryAuditCycleRule]

    def validate(self, item: PrimaryAuditCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAuditCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAuditCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_audit_cycle_validator() -> PrimaryAuditCycleValidator:
    return PrimaryAuditCycleValidator(
        rules=[PrimaryAuditCycleRequiredSegmentRule(message="primary audit cycle needs a value"), PrimaryAuditCycleMinimumRangeRule(min=4.3, max=4775.0), PrimaryAuditCycleAllowedCodeRule(allowed=[]), PrimaryAuditCycleCodeLengthRule(max_length=1000)],
    )


class PrimaryAuditCycleStore(Protocol):
    """Keeps primary audit cycles by code."""

    def find(self, code: str) -> PrimaryAuditCycle | None: ...

    def save(self, item: PrimaryAuditCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAuditCycle]: ...


@dataclass
class MemoryPrimaryAuditCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAuditCycle]
    order: list[str]

    def find(self, code: str) -> PrimaryAuditCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAuditCycle) -> None:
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

    def list(self) -> list[PrimaryAuditCycle]:
        out: list[PrimaryAuditCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_audit_cycle_store() -> PrimaryAuditCycleStore:
    return MemoryPrimaryAuditCycleStore(items={}, order=[])


@dataclass
class CachedPrimaryAuditCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAuditCycleStore
    entries: dict[str, PrimaryAuditCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAuditCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAuditCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAuditCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAuditCycle]:
        return self.inner.list()


def new_cached_primary_audit_cycle_store(
    inner: MemoryPrimaryAuditCycleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAuditCycleStore:
    return CachedPrimaryAuditCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryAuditCycleQuery:
    """Selects primary audit cycles. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAuditCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAuditCycle]) -> list[PrimaryAuditCycle]:
        matched: list[PrimaryAuditCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_audit_cycles(
    store: PrimaryAuditCycleStore,
    query: PrimaryAuditCycleQuery,
) -> list[PrimaryAuditCycle]:
    return query.apply(store.list())


class PrimaryAuditCycleFactor(Protocol):
    """One step of the primary audit cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAuditCycle, value: float) -> float: ...


@dataclass
class FlaggedPrimaryAuditCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryAuditCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryAuditCycleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: PrimaryAuditCycle, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class RoundingPrimaryAuditCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryAuditCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryAuditCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAuditCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryAuditCycleEngine:
    """Runs the primary audit cycle steps in order and keeps a trace of each."""

    steps: list[PrimaryAuditCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryAuditCycle) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAuditCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_audit_cycle_engine(flags: Registry) -> PrimaryAuditCycleEngine:
    return PrimaryAuditCycleEngine(
        steps=[FlaggedPrimaryAuditCycleAdjuster(flags=flags, flag="primary-audit-cycle-scheduled", percent=4.0), PrimaryAuditCycleStartsAtOffsetAdjuster(weight=1.96), RoundingPrimaryAuditCycleAdjuster(step=1.0), MinimumPrimaryAuditCycleAdjuster(minimum=2.4)],
        trace=[],
        floor=0.2,
        ceiling=60971.6,
    )


@dataclass
class PrimaryAuditCycleReport:
    """Totals of primary audit cycles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_audit_cycle_report(
    title: str,
    items: list[PrimaryAuditCycle],
    clock: Clock,
) -> PrimaryAuditCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryAuditCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryAuditCycleCoordinator:
    """Moves primary audit cycles through their life cycle and keeps a journal of what it did."""

    store: PrimaryAuditCycleStore
    validator: PrimaryAuditCycleValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryAuditCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAuditCycleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAuditCycleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit cycle {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_audit_cycle_coordinator(
    store: PrimaryAuditCycleStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryAuditCycleCoordinator:
    return PrimaryAuditCycleCoordinator(
        store=store,
        validator=default_primary_audit_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_audit_cycle_engine(flags),
    )


def normalize_primary_audit_cycle_code(code: str) -> str:
    """Puts a primary audit cycle code in its canonical PAC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAC-"):
        return clean
    return f"PAC-{clean.replace(' ', '-')}"


def primary_audit_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def primary_audit_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9622.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_audit_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
