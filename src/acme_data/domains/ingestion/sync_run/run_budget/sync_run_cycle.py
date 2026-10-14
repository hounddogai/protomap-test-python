"""Sync run cycles: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.reservation.throttle_reservation import ThrottleReservation
from acme_data.domains.ingestion.throttle.reservation.throttle_rule import throttle_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunCycleStatus(StrEnum):
    """Where a sync run cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SyncRunCycle:
    """The record of a sync run cycle and its current status."""

    code: str
    name: str
    score: float
    checksum: str
    duration_minutes: int
    null_ratio: float
    status: SyncRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SyncRunCycleStatus) -> bool:
        match self.status:
            case SyncRunCycleStatus.DRAFT:
                return next_ == SyncRunCycleStatus.CLOSED
            case SyncRunCycleStatus.PENDING:
                return next_ == SyncRunCycleStatus.ACTIVE or next_ == SyncRunCycleStatus.SUSPENDED
            case SyncRunCycleStatus.ACTIVE:
                match next_:
                    case SyncRunCycleStatus.CLOSED:
                        return True
                return False
            case SyncRunCycleStatus.SUSPENDED:
                match next_:
                    case SyncRunCycleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(self.score - float(self.duration_minutes), 2)

    def copy(self) -> SyncRunCycle:
        return SyncRunCycle(
            code=self.code,
            name=self.name,
            score=self.score,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_cycle(code: str, name: str) -> SyncRunCycle:
    """Starts a sync run cycle in status draft."""
    return SyncRunCycle(
        code=code,
        name=name,
        score=0.0,
        checksum="",
        duration_minutes=0,
        null_ratio=0.0,
        status=SyncRunCycleStatus.DRAFT,
    )


class SyncRunCycleRule(Protocol):
    """A rule a sync run cycle must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunCycle) -> list[str]: ...


@dataclass
class SyncRunCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunCycle) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunCycleRequiredChecksumRule:
    message: str

    def check(self, item: SyncRunCycle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunCycleRequiredNameRule:
    message: str

    def check(self, item: SyncRunCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunCycleRequiredCodeRule:
    message: str

    def check(self, item: SyncRunCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunCycle) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class SyncRunCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SyncRunCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class SyncRunCycleValidator:
    """Runs every rule of a sync run cycle."""

    rules: list[SyncRunCycleRule]

    def validate(self, item: SyncRunCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_cycle_validator() -> SyncRunCycleValidator:
    return SyncRunCycleValidator(
        rules=[SyncRunCycleDurationMinutesRangeRule(min=120, max=255), SyncRunCycleRequiredChecksumRule(message="sync run cycle needs this field"), SyncRunCycleRequiredNameRule(message="sync run cycle needs a value"), SyncRunCycleRequiredCodeRule(message="sync run cycle needs an entry"), SyncRunCycleScoreRangeRule(min=7.1, max=2946.9), SyncRunCycleAllowedCodeRule(allowed=["default", "global"])],
    )


class SyncRunCycleStore(Protocol):
    """Keeps sync run cycles by code."""

    def find(self, code: str) -> SyncRunCycle | None: ...

    def save(self, item: SyncRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunCycle]: ...


@dataclass
class MemorySyncRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunCycle]
    order: list[str]

    def find(self, code: str) -> SyncRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunCycle) -> None:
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

    def list(self) -> list[SyncRunCycle]:
        out: list[SyncRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_cycle_store() -> SyncRunCycleStore:
    return MemorySyncRunCycleStore(items={}, order=[])


@dataclass
class CachedSyncRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunCycleStore
    entries: dict[str, SyncRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunCycle]:
        return self.inner.list()


def new_cached_sync_run_cycle_store(inner: MemorySyncRunCycleStore, ttl: int, clock: Clock) -> SyncRunCycleStore:
    return CachedSyncRunCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunCycleQuery:
    """Selects sync run cycles. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunCycle]) -> list[SyncRunCycle]:
        matched: list[SyncRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_cycles(store: SyncRunCycleStore, query: SyncRunCycleQuery) -> list[SyncRunCycle]:
    return query.apply(store.list())


class SyncRunCycleAdjuster(Protocol):
    """One step of the sync run cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunCycle, value: float) -> float: ...


@dataclass
class PercentSyncRunCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSyncRunCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSyncRunCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSyncRunCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SyncRunCycleEngine:
    """Runs the sync run cycle steps in order and keeps a trace of each."""

    steps: list[SyncRunCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunCycle) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_cycle_engine(flags: Registry) -> SyncRunCycleEngine:
    return SyncRunCycleEngine(
        steps=[PercentSyncRunCycleAdjuster(percent=10.7), FlaggedSyncRunCycleAdjuster(flags=flags, flag="sync-run-cycle-global", percent=9.9), RoundingSyncRunCycleAdjuster(step=0.25), CapSyncRunCycleAdjuster(cap=26103.0)],
        trace=[],
        floor=1.1,
        ceiling=58718.5,
    )


@dataclass
class SyncRunCycleReport:
    """Totals of sync run cycles by name."""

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


def build_sync_run_cycle_report(title: str, items: list[SyncRunCycle], clock: Clock) -> SyncRunCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SyncRunCycleCoordinator:
    """Moves sync run cycles through their life cycle and keeps a journal of what it did."""

    store: SyncRunCycleStore
    validator: SyncRunCycleValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunCycleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunCycleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run cycle {code} not found")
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


def new_sync_run_cycle_coordinator(
    store: SyncRunCycleStore,
    clock: Clock,
    flags: Registry,
) -> SyncRunCycleCoordinator:
    return SyncRunCycleCoordinator(
        store=store,
        validator=default_sync_run_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_cycle_engine(flags),
    )


def classify_sync_run_cycle(score: float) -> str:
    """Names the band a sync run cycle score falls in."""
    if score < 36.4:
        return "watch"
    if score < 70.8:
        return "low"
    return "ok"


def sync_run_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67956.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67956.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_throttle_reservations_for_cycle(items: list[ThrottleReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_sync_run_cycles_from_reservation(items: list[ThrottleReservation]) -> list[SyncRunCycle]:
    out: list[SyncRunCycle] = []
    for item in items:
        derived = new_sync_run_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_sync_run_cycle(item: SyncRunCycle) -> float:
    return throttle_rule_weight(4, True)
