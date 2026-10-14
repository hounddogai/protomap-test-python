"""View ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewLedgerStatus(StrEnum):
    """Where a view ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewLedger:
    """One view ledger, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    phone: str
    attributes: dict[str, str]
    grace_days: int
    margin: float
    status: ViewLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewLedgerStatus) -> bool:
        match self.status:
            case ViewLedgerStatus.IDLE:
                match next_:
                    case ViewLedgerStatus.READY | ViewLedgerStatus.STOPPED:
                        return True
                return False
            case ViewLedgerStatus.WARMING:
                return next_ == ViewLedgerStatus.STOPPED
            case ViewLedgerStatus.READY:
                match next_:
                    case ViewLedgerStatus.STOPPED:
                        return True
                return False
            case ViewLedgerStatus.DRAINING:
                return next_ == ViewLedgerStatus.STOPPED
        return False

    def move_to(self, next_: ViewLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.margin - float(self.grace_days), 2)

    def copy(self) -> ViewLedger:
        return ViewLedger(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            phone=self.phone,
            attributes=self.attributes,
            grace_days=self.grace_days,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_ledger(code: str, name: str) -> ViewLedger:
    """Starts a view ledger in status idle."""
    return ViewLedger(
        code=code,
        name=name,
        row_count=0,
        phone="",
        attributes={},
        grace_days=0,
        margin=0.0,
        status=ViewLedgerStatus.IDLE,
    )


class ViewLedgerRule(Protocol):
    """A rule a view ledger must pass. Check returns its problems, or none."""

    def check(self, item: ViewLedger) -> list[str]: ...


@dataclass
class ViewLedgerNameLengthRule:
    max_length: int

    def check(self, item: ViewLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ViewLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewLedgerPhoneLengthRule:
    max_length: int

    def check(self, item: ViewLedger) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewLedgerRequiredNameRule:
    message: str

    def check(self, item: ViewLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewLedgerRequiredPhoneRule:
    message: str

    def check(self, item: ViewLedger) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewLedgerRequiredCodeRule:
    message: str

    def check(self, item: ViewLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewLedgerValidator:
    """Runs every rule of a view ledger."""

    rules: list[ViewLedgerRule]

    def validate(self, item: ViewLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_ledger_validator() -> ViewLedgerValidator:
    return ViewLedgerValidator(
        rules=[ViewLedgerNameLengthRule(max_length=255), ViewLedgerCodeLengthRule(max_length=255), ViewLedgerPhoneLengthRule(max_length=3600), ViewLedgerRequiredNameRule(message="view ledger needs an entry"), ViewLedgerRequiredPhoneRule(message="view ledger needs this field"), ViewLedgerRequiredCodeRule(message="view ledger needs a value")],
    )


class ViewLedgerStore(Protocol):
    """Keeps view ledgers by code."""

    def find(self, code: str) -> ViewLedger | None: ...

    def save(self, item: ViewLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewLedger]: ...


@dataclass
class MemoryViewLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewLedger]
    order: list[str]

    def find(self, code: str) -> ViewLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewLedger) -> None:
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

    def list(self) -> list[ViewLedger]:
        out: list[ViewLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_ledger_store() -> ViewLedgerStore:
    return MemoryViewLedgerStore(items={}, order=[])


@dataclass
class CachedViewLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewLedgerStore
    entries: dict[str, ViewLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewLedger]:
        return self.inner.list()


def new_cached_view_ledger_store(inner: MemoryViewLedgerStore, ttl: int, clock: Clock) -> ViewLedgerStore:
    return CachedViewLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewLedgerQuery:
    """Selects view ledgers. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewLedger]) -> list[ViewLedger]:
        matched: list[ViewLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_ledgers(store: ViewLedgerStore, query: ViewLedgerQuery) -> list[ViewLedger]:
    return query.apply(store.list())


class ViewLedgerModifier(Protocol):
    """One step of the view ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewLedger, value: float) -> float: ...


@dataclass
class FlaggedViewLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumViewLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentViewLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewLedgerEngine:
    """Runs the view ledger steps in order and keeps a trace of each."""

    steps: list[ViewLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewLedger) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_ledger_engine(flags: Registry) -> ViewLedgerEngine:
    return ViewLedgerEngine(
        steps=[FlaggedViewLedgerAdjuster(flags=flags, flag="view-ledger-batched", percent=-9.0), MinimumViewLedgerAdjuster(minimum=10.7), PercentViewLedgerAdjuster(percent=16.9)],
        trace=[],
        floor=3.9,
        ceiling=4363.5,
    )


@dataclass
class ViewLedgerReport:
    """Totals of view ledgers by name."""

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


def build_view_ledger_report(title: str, items: list[ViewLedger], clock: Clock) -> ViewLedgerReport:
    groups: dict[str, list[ViewLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ViewLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewLedgerDesk:
    """Moves view ledgers through their life cycle and keeps a journal of what it did."""

    store: ViewLedgerStore
    validator: ViewLedgerValidator
    clock: Clock
    journal: list[str]
    engine: ViewLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_view_ledger_desk(store: ViewLedgerStore, clock: Clock, flags: Registry) -> ViewLedgerDesk:
    return ViewLedgerDesk(
        store=store,
        validator=default_view_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_view_ledger_engine(flags),
    )


def view_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38668.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38668.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_view_ledger_code(code: str) -> str:
    """Puts a view ledger code in its canonical VL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VL-"):
        return clean
    return f"VL-{clean.replace(' ', '-')}"
