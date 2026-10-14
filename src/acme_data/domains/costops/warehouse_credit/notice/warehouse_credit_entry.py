"""Warehouse credit entries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditEntryStatus(StrEnum):
    """Where a warehouse credit entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditEntry:
    """One warehouse credit entry, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    name: str
    attributes: dict[str, str]
    score: float
    status: WarehouseCreditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditEntryStatus) -> bool:
        match self.status:
            case WarehouseCreditEntryStatus.IDLE:
                match next_:
                    case WarehouseCreditEntryStatus.WARMING:
                        return True
                return False
            case WarehouseCreditEntryStatus.WARMING:
                match next_:
                    case WarehouseCreditEntryStatus.READY | WarehouseCreditEntryStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditEntryStatus.READY:
                match next_:
                    case WarehouseCreditEntryStatus.DRAINING | WarehouseCreditEntryStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditEntryStatus.DRAINING:
                match next_:
                    case WarehouseCreditEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'warehouse credit entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> WarehouseCreditEntry:
        return WarehouseCreditEntry(
            code=self.code,
            label=self.label,
            visible=self.visible,
            name=self.name,
            attributes=self.attributes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_entry(code: str, label: str) -> WarehouseCreditEntry:
    """Starts a warehouse credit entry in status idle."""
    return WarehouseCreditEntry(
        code=code,
        label=label,
        visible=False,
        name="",
        attributes={},
        score=0.0,
        status=WarehouseCreditEntryStatus.IDLE,
    )


class WarehouseCreditEntryRule(Protocol):
    """A rule a warehouse credit entry must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditEntry) -> list[str]: ...


@dataclass
class WarehouseCreditEntryRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditEntryRequiredNameRule:
    message: str

    def check(self, item: WarehouseCreditEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditEntryVisibleGuardRule:
    limit: float

    def check(self, item: WarehouseCreditEntry) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class WarehouseCreditEntryValidator:
    """Runs every rule of a warehouse credit entry."""

    rules: list[WarehouseCreditEntryRule]

    def validate(self, item: WarehouseCreditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_entry_validator() -> WarehouseCreditEntryValidator:
    return WarehouseCreditEntryValidator(
        rules=[WarehouseCreditEntryRequiredLabelRule(message="warehouse credit entry needs a value"), WarehouseCreditEntryRequiredNameRule(message="warehouse credit entry needs a value"), WarehouseCreditEntryVisibleGuardRule(limit=6.4)],
    )


class WarehouseCreditEntryStore(Protocol):
    """Keeps warehouse credit entries by code."""

    def find(self, code: str) -> WarehouseCreditEntry | None: ...

    def save(self, item: WarehouseCreditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditEntry]: ...


@dataclass
class MemoryWarehouseCreditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditEntry]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditEntry) -> None:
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

    def list(self) -> list[WarehouseCreditEntry]:
        out: list[WarehouseCreditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_entry_store() -> WarehouseCreditEntryStore:
    return MemoryWarehouseCreditEntryStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditEntryStore
    entries: dict[str, WarehouseCreditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditEntry]:
        return self.inner.list()


def new_cached_warehouse_credit_entry_store(
    inner: MemoryWarehouseCreditEntryStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditEntryStore:
    return CachedWarehouseCreditEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditEntryQuery:
    """Selects warehouse credit entries. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditEntry]) -> list[WarehouseCreditEntry]:
        matched: list[WarehouseCreditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_entries(
    store: WarehouseCreditEntryStore,
    query: WarehouseCreditEntryQuery,
) -> list[WarehouseCreditEntry]:
    return query.apply(store.list())


class WarehouseCreditEntryModifier(Protocol):
    """One step of the warehouse credit entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditEntry, value: float) -> float: ...


@dataclass
class RoundingWarehouseCreditEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelWarehouseCreditEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WarehouseCreditEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWarehouseCreditEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WarehouseCreditEntryScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: WarehouseCreditEntry, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class WarehouseCreditEntryEngine:
    """Runs the warehouse credit entry steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WarehouseCreditEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_warehouse_credit_entry_engine() -> WarehouseCreditEntryEngine:
    return WarehouseCreditEntryEngine(
        steps=[RoundingWarehouseCreditEntryAdjuster(step=1.0), LabelWarehouseCreditEntryAdjuster(factors={"south": 0.91}), CapWarehouseCreditEntryAdjuster(cap=552.0), WarehouseCreditEntryScoreOffsetAdjuster(weight=0.68)],
        trace=[],
        floor=1.5,
        ceiling=77995.7,
    )


@dataclass
class WarehouseCreditEntryReport:
    """Totals of warehouse credit entries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_warehouse_credit_entry_report(
    title: str,
    items: list[WarehouseCreditEntry],
    clock: Clock,
) -> WarehouseCreditEntryReport:
    groups: dict[str, list[WarehouseCreditEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WarehouseCreditEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditEntryManager:
    """Moves warehouse credit entries through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditEntryStore
    validator: WarehouseCreditEntryValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit entry {code} not found")
        result = self.engine.price(item)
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


def new_warehouse_credit_entry_manager(
    store: WarehouseCreditEntryStore,
    clock: Clock,
) -> WarehouseCreditEntryManager:
    return WarehouseCreditEntryManager(
        store=store,
        validator=default_warehouse_credit_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_entry_engine(),
    )


def normalize_warehouse_credit_entry_code(code: str) -> str:
    """Puts a warehouse credit entry code in its canonical WCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCE-"):
        return clean
    return f"WCE-{clean.replace(' ', '-')}"


def warehouse_credit_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def warehouse_credit_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
