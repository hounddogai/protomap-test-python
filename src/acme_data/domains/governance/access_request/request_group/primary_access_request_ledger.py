"""Primary access request ledgers: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryAccessRequestLedgerStatus(StrEnum):
    """Where a primary access request ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryAccessRequestLedger:
    """The record of a primary access request ledger and its current status."""

    code: str
    title: str
    unit: str
    summary: str
    contact_email: str
    revision: int
    owner_id: str
    window_days: int
    status: PrimaryAccessRequestLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAccessRequestLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAccessRequestLedgerStatus) -> bool:
        match self.status:
            case PrimaryAccessRequestLedgerStatus.REQUESTED:
                return next_ == PrimaryAccessRequestLedgerStatus.GRANTED or next_ == PrimaryAccessRequestLedgerStatus.REVOKED
            case PrimaryAccessRequestLedgerStatus.GRANTED:
                match next_:
                    case PrimaryAccessRequestLedgerStatus.REVOKED | PrimaryAccessRequestLedgerStatus.EXPIRED:
                        return True
                return False
            case PrimaryAccessRequestLedgerStatus.REVOKED:
                return next_ == PrimaryAccessRequestLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryAccessRequestLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary access request ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.revision) * float(self.window_days), 2)

    def copy(self) -> PrimaryAccessRequestLedger:
        return PrimaryAccessRequestLedger(
            code=self.code,
            title=self.title,
            unit=self.unit,
            summary=self.summary,
            contact_email=self.contact_email,
            revision=self.revision,
            owner_id=self.owner_id,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_access_request_ledger(code: str, title: str) -> PrimaryAccessRequestLedger:
    """Starts a primary access request ledger in status requested."""
    return PrimaryAccessRequestLedger(
        code=code,
        title=title,
        unit="",
        summary="",
        contact_email="",
        revision=0,
        owner_id="",
        window_days=0,
        status=PrimaryAccessRequestLedgerStatus.REQUESTED,
    )


class PrimaryAccessRequestLedgerRule(Protocol):
    """A rule a primary access request ledger must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]: ...


@dataclass
class PrimaryAccessRequestLedgerCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAccessRequestLedgerRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAccessRequestLedgerRequiredTitleRule:
    message: str

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAccessRequestLedgerTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAccessRequestLedgerRequiredUnitRule:
    message: str

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAccessRequestLedgerSummaryLengthRule:
    max_length: int

    def check(self, item: PrimaryAccessRequestLedger) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAccessRequestLedgerValidator:
    """Runs every rule of a primary access request ledger."""

    rules: list[PrimaryAccessRequestLedgerRule]

    def validate(self, item: PrimaryAccessRequestLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryAccessRequestLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAccessRequestLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_access_request_ledger_validator() -> PrimaryAccessRequestLedgerValidator:
    return PrimaryAccessRequestLedgerValidator(
        rules=[PrimaryAccessRequestLedgerCodeLengthRule(max_length=86400), PrimaryAccessRequestLedgerRevisionRangeRule(min=120, max=86400), PrimaryAccessRequestLedgerRequiredTitleRule(message="primary access request ledger needs an entry"), PrimaryAccessRequestLedgerTitleLengthRule(max_length=1000), PrimaryAccessRequestLedgerRequiredUnitRule(message="primary access request ledger needs an entry"), PrimaryAccessRequestLedgerSummaryLengthRule(max_length=64)],
    )


class PrimaryAccessRequestLedgerStore(Protocol):
    """Keeps primary access request ledgers by code."""

    def find(self, code: str) -> PrimaryAccessRequestLedger | None: ...

    def save(self, item: PrimaryAccessRequestLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAccessRequestLedger]: ...


@dataclass
class MemoryPrimaryAccessRequestLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAccessRequestLedger]
    order: list[str]

    def find(self, code: str) -> PrimaryAccessRequestLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAccessRequestLedger) -> None:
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

    def list(self) -> list[PrimaryAccessRequestLedger]:
        out: list[PrimaryAccessRequestLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_access_request_ledger_store() -> PrimaryAccessRequestLedgerStore:
    return MemoryPrimaryAccessRequestLedgerStore(items={}, order=[])


@dataclass
class CachedPrimaryAccessRequestLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAccessRequestLedgerStore
    entries: dict[str, PrimaryAccessRequestLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAccessRequestLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAccessRequestLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAccessRequestLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAccessRequestLedger]:
        return self.inner.list()


def new_cached_primary_access_request_ledger_store(
    inner: MemoryPrimaryAccessRequestLedgerStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAccessRequestLedgerStore:
    return CachedPrimaryAccessRequestLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAccessRequestLedgerQuery:
    """Selects primary access request ledgers. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAccessRequestLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAccessRequestLedger]) -> list[PrimaryAccessRequestLedger]:
        matched: list[PrimaryAccessRequestLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_access_request_ledgers(
    store: PrimaryAccessRequestLedgerStore,
    query: PrimaryAccessRequestLedgerQuery,
) -> list[PrimaryAccessRequestLedger]:
    return query.apply(store.list())


class PrimaryAccessRequestLedgerAdjuster(Protocol):
    """One step of the primary access request ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAccessRequestLedger, value: float) -> float: ...


@dataclass
class FlaggedPrimaryAccessRequestLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryAccessRequestLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryAccessRequestLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryAccessRequestLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryAccessRequestLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAccessRequestLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryAccessRequestLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAccessRequestLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitPrimaryAccessRequestLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PrimaryAccessRequestLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryAccessRequestLedgerEngine:
    """Runs the primary access request ledger steps in order and keeps a trace of each."""

    steps: list[PrimaryAccessRequestLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryAccessRequestLedger) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAccessRequestLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_access_request_ledger_engine(flags: Registry) -> PrimaryAccessRequestLedgerEngine:
    return PrimaryAccessRequestLedgerEngine(
        steps=[FlaggedPrimaryAccessRequestLedgerAdjuster(flags=flags, flag="primary-access-request-ledger-weighted", percent=9.4), CapPrimaryAccessRequestLedgerAdjuster(cap=43134.0), MinimumPrimaryAccessRequestLedgerAdjuster(minimum=15.2), TieredPrimaryAccessRequestLedgerAdjuster(bounds=[1022.0, 6961.0, 8274.0], rates=[0.88, 1.19, 0.86]), UnitPrimaryAccessRequestLedgerAdjuster(factors={"east": 0.75, "central": 0.79, "west": 1.28})],
        trace=[],
        floor=1.5,
        ceiling=56119.3,
    )


@dataclass
class PrimaryAccessRequestLedgerReport:
    """Totals of primary access request ledgers by unit."""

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


def build_primary_access_request_ledger_report(
    title: str,
    items: list[PrimaryAccessRequestLedger],
    clock: Clock,
) -> PrimaryAccessRequestLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryAccessRequestLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryAccessRequestLedgerManager:
    """Moves primary access request ledgers through their life cycle and keeps a journal of what it did."""

    store: PrimaryAccessRequestLedgerStore
    validator: PrimaryAccessRequestLedgerValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryAccessRequestLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary access request ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAccessRequestLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary access request ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAccessRequestLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary access request ledger {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_access_request_ledger_manager(
    store: PrimaryAccessRequestLedgerStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryAccessRequestLedgerManager:
    return PrimaryAccessRequestLedgerManager(
        store=store,
        validator=default_primary_access_request_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_access_request_ledger_engine(flags),
    )


def primary_access_request_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36388.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36388.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_primary_access_request_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_access_request_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_access_request_ledger(score: float) -> str:
    """Names the band a primary access request ledger score falls in."""
    if score < 15.4:
        return "minimal"
    if score < 75.8:
        return "critical"
    if score < 81.9:
        return "watch"
    if score < 94.2:
        return "medium"
    return "elevated"
