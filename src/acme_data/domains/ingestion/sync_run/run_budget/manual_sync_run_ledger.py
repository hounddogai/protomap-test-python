"""Manual sync run ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualSyncRunLedgerStatus(StrEnum):
    """Where a manual sync run ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualSyncRunLedger:
    """A manual sync run ledger as the sync run team keeps it."""

    code: str
    name: str
    pinned: bool
    null_ratio: float
    budget: float
    owner_id: str
    title: str
    duration_minutes: int
    status: ManualSyncRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSyncRunLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualSyncRunLedgerStatus) -> bool:
        match self.status:
            case ManualSyncRunLedgerStatus.NEW:
                return next_ == ManualSyncRunLedgerStatus.QUEUED
            case ManualSyncRunLedgerStatus.QUEUED:
                match next_:
                    case ManualSyncRunLedgerStatus.FAILED:
                        return True
                return False
            case ManualSyncRunLedgerStatus.RUNNING:
                return next_ == ManualSyncRunLedgerStatus.DONE or next_ == ManualSyncRunLedgerStatus.FAILED
            case ManualSyncRunLedgerStatus.DONE:
                return next_ == ManualSyncRunLedgerStatus.FAILED
        return False

    def move_to(self, next_: ManualSyncRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual sync run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.duration_minutes) - self.null_ratio, 2)

    def copy(self) -> ManualSyncRunLedger:
        return ManualSyncRunLedger(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            null_ratio=self.null_ratio,
            budget=self.budget,
            owner_id=self.owner_id,
            title=self.title,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_sync_run_ledger(code: str, name: str) -> ManualSyncRunLedger:
    """Starts a manual sync run ledger in status new."""
    return ManualSyncRunLedger(
        code=code,
        name=name,
        pinned=False,
        null_ratio=0.0,
        budget=0.0,
        owner_id="",
        title="",
        duration_minutes=0,
        status=ManualSyncRunLedgerStatus.NEW,
    )


class ManualSyncRunLedgerRule(Protocol):
    """A rule a manual sync run ledger must pass. Check returns its problems, or none."""

    def check(self, item: ManualSyncRunLedger) -> list[str]: ...


@dataclass
class ManualSyncRunLedgerPinnedGuardRule:
    limit: float

    def check(self, item: ManualSyncRunLedger) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualSyncRunLedgerDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ManualSyncRunLedger) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ManualSyncRunLedgerRequiredNameRule:
    message: str

    def check(self, item: ManualSyncRunLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSyncRunLedgerValidator:
    """Runs every rule of a manual sync run ledger."""

    rules: list[ManualSyncRunLedgerRule]

    def validate(self, item: ManualSyncRunLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualSyncRunLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSyncRunLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_sync_run_ledger_validator() -> ManualSyncRunLedgerValidator:
    return ManualSyncRunLedgerValidator(
        rules=[ManualSyncRunLedgerPinnedGuardRule(limit=3.2), ManualSyncRunLedgerDurationMinutesRangeRule(min=80, max=255), ManualSyncRunLedgerRequiredNameRule(message="manual sync run ledger needs an entry")],
    )


class ManualSyncRunLedgerStore(Protocol):
    """Keeps manual sync run ledgers by code."""

    def find(self, code: str) -> ManualSyncRunLedger | None: ...

    def save(self, item: ManualSyncRunLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSyncRunLedger]: ...


@dataclass
class MemoryManualSyncRunLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSyncRunLedger]
    order: list[str]

    def find(self, code: str) -> ManualSyncRunLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSyncRunLedger) -> None:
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

    def list(self) -> list[ManualSyncRunLedger]:
        out: list[ManualSyncRunLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_sync_run_ledger_store() -> ManualSyncRunLedgerStore:
    return MemoryManualSyncRunLedgerStore(items={}, order=[])


@dataclass
class CachedManualSyncRunLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSyncRunLedgerStore
    entries: dict[str, ManualSyncRunLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSyncRunLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSyncRunLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSyncRunLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSyncRunLedger]:
        return self.inner.list()


def new_cached_manual_sync_run_ledger_store(
    inner: MemoryManualSyncRunLedgerStore,
    ttl: int,
    clock: Clock,
) -> ManualSyncRunLedgerStore:
    return CachedManualSyncRunLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSyncRunLedgerQuery:
    """Selects manual sync run ledgers. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSyncRunLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSyncRunLedger]) -> list[ManualSyncRunLedger]:
        matched: list[ManualSyncRunLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_sync_run_ledgers(
    store: ManualSyncRunLedgerStore,
    query: ManualSyncRunLedgerQuery,
) -> list[ManualSyncRunLedger]:
    return query.apply(store.list())


class ManualSyncRunLedgerFactor(Protocol):
    """One step of the manual sync run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSyncRunLedger, value: float) -> float: ...


@dataclass
class MinimumManualSyncRunLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualSyncRunLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualSyncRunLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualSyncRunLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameManualSyncRunLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualSyncRunLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualSyncRunLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualSyncRunLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualSyncRunLedgerDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ManualSyncRunLedger, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class ManualSyncRunLedgerEngine:
    """Runs the manual sync run ledger steps in order and keeps a trace of each."""

    steps: list[ManualSyncRunLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualSyncRunLedger) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[ManualSyncRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_sync_run_ledger_engine() -> ManualSyncRunLedgerEngine:
    return ManualSyncRunLedgerEngine(
        steps=[MinimumManualSyncRunLedgerAdjuster(minimum=16.8), RoundingManualSyncRunLedgerAdjuster(step=0.5), NameManualSyncRunLedgerAdjuster(factors={"south": 1.1}), TieredManualSyncRunLedgerAdjuster(bounds=[1576.0, 2281.0, 3003.0, 7576.0], rates=[1.2, 0.93, 1.06, 0.84]), ManualSyncRunLedgerDurationMinutesOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=3.8,
        ceiling=41467.2,
    )


@dataclass
class ManualSyncRunLedgerReport:
    """Totals of manual sync run ledgers by name."""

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


def build_manual_sync_run_ledger_report(
    title: str,
    items: list[ManualSyncRunLedger],
    clock: Clock,
) -> ManualSyncRunLedgerReport:
    groups: dict[str, list[ManualSyncRunLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualSyncRunLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ManualSyncRunLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualSyncRunLedgerDesk:
    """Moves manual sync run ledgers through their life cycle and keeps a journal of what it did."""

    store: ManualSyncRunLedgerStore
    validator: ManualSyncRunLedgerValidator
    clock: Clock
    journal: list[str]
    engine: ManualSyncRunLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual sync run ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSyncRunLedgerStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual sync run ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSyncRunLedgerStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual sync run ledger {code} not found")
        result = self.engine.price(item)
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


def new_manual_sync_run_ledger_desk(store: ManualSyncRunLedgerStore, clock: Clock) -> ManualSyncRunLedgerDesk:
    return ManualSyncRunLedgerDesk(
        store=store,
        validator=default_manual_sync_run_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_sync_run_ledger_engine(),
    )


def manual_sync_run_ledger_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_manual_sync_run_ledger(score: float) -> str:
    """Names the band a manual sync run ledger score falls in."""
    if score < 9.2:
        return "elevated"
    if score < 62.5:
        return "critical"
    if score < 83.8:
        return "medium"
    return "ok"


def manual_sync_run_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_manual_sync_run_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
