"""Steward entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StewardEntryStatus(StrEnum):
    """Where a steward entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardEntry:
    """The record of a steward entry and its current status."""

    code: str
    name: str
    cost: float
    job_id: str
    null_ratio: float
    status: StewardEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardEntryStatus) -> bool:
        match self.status:
            case StewardEntryStatus.REQUESTED:
                return next_ == StewardEntryStatus.REVOKED
            case StewardEntryStatus.GRANTED:
                match next_:
                    case StewardEntryStatus.REVOKED:
                        return True
                return False
            case StewardEntryStatus.REVOKED:
                match next_:
                    case StewardEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.cost + self.null_ratio, 2)

    def copy(self) -> StewardEntry:
        return StewardEntry(
            code=self.code,
            name=self.name,
            cost=self.cost,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_entry(code: str, name: str) -> StewardEntry:
    """Starts a steward entry in status requested."""
    return StewardEntry(
        code=code,
        name=name,
        cost=0.0,
        job_id="",
        null_ratio=0.0,
        status=StewardEntryStatus.REQUESTED,
    )


class StewardEntryRule(Protocol):
    """A rule a steward entry must pass. Check returns its problems, or none."""

    def check(self, item: StewardEntry) -> list[str]: ...


@dataclass
class StewardEntryCostRangeRule:
    min: float
    max: float

    def check(self, item: StewardEntry) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class StewardEntryNameLengthRule:
    max_length: int

    def check(self, item: StewardEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardEntryRequiredCodeRule:
    message: str

    def check(self, item: StewardEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardEntryCodeLengthRule:
    max_length: int

    def check(self, item: StewardEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardEntryCodePrefixRule:
    prefix: str

    def check(self, item: StewardEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardEntryNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StewardEntry) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class StewardEntryValidator:
    """Runs every rule of a steward entry."""

    rules: list[StewardEntryRule]

    def validate(self, item: StewardEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_entry_validator() -> StewardEntryValidator:
    return StewardEntryValidator(
        rules=[StewardEntryCostRangeRule(min=6.7, max=4492.9), StewardEntryNameLengthRule(max_length=64), StewardEntryRequiredCodeRule(message="steward entry needs an entry"), StewardEntryCodeLengthRule(max_length=32), StewardEntryCodePrefixRule(prefix="OPS"), StewardEntryNullRatioRangeRule(min=3.3, max=2820.0)],
    )


class StewardEntryStore(Protocol):
    """Keeps steward entries by code."""

    def find(self, code: str) -> StewardEntry | None: ...

    def save(self, item: StewardEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardEntry]: ...


@dataclass
class MemoryStewardEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardEntry]
    order: list[str]

    def find(self, code: str) -> StewardEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardEntry) -> None:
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

    def list(self) -> list[StewardEntry]:
        out: list[StewardEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_entry_store() -> StewardEntryStore:
    return MemoryStewardEntryStore(items={}, order=[])


@dataclass
class CachedStewardEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardEntryStore
    entries: dict[str, StewardEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardEntry]:
        return self.inner.list()


def new_cached_steward_entry_store(inner: MemoryStewardEntryStore, ttl: int, clock: Clock) -> StewardEntryStore:
    return CachedStewardEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardEntryQuery:
    """Selects steward entries. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardEntry]) -> list[StewardEntry]:
        matched: list[StewardEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_entries(store: StewardEntryStore, query: StewardEntryQuery) -> list[StewardEntry]:
    return query.apply(store.list())


class StewardEntryModifier(Protocol):
    """One step of the steward entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardEntry, value: float) -> float: ...


@dataclass
class RoundingStewardEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStewardEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStewardEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStewardEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStewardEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameStewardEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StewardEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardEntryEngine:
    """Runs the steward entry steps in order and keeps a trace of each."""

    steps: list[StewardEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardEntry) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_entry_engine(flags: Registry) -> StewardEntryEngine:
    return StewardEntryEngine(
        steps=[RoundingStewardEntryAdjuster(step=0.05), FlaggedStewardEntryAdjuster(flags=flags, flag="steward-entry-fallback", percent=-4.7), CapStewardEntryAdjuster(cap=21351.0), PercentStewardEntryAdjuster(percent=-20.2), MinimumStewardEntryAdjuster(minimum=11.9), NameStewardEntryAdjuster(factors={"central": 1.09, "north": 1.09, "south": 0.78})],
        trace=[],
        floor=3.7,
        ceiling=28286.3,
    )


@dataclass
class StewardEntryView:
    """How screens and exports show a steward entry."""

    code: str
    name: str
    cost: str
    job_id: str
    null_ratio: str
    status_label: str


def to_steward_entry_view(item: StewardEntry) -> StewardEntryView:
    return StewardEntryView(
        code=item.code,
        name=truncate(item.name, 80),
        cost=format(item.cost, ".2f"),
        job_id=truncate(item.job_id, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_entry_views(items: list[StewardEntry]) -> list[StewardEntryView]:
    views: list[StewardEntryView] = []
    for item in items:
        views.append(to_steward_entry_view(item))
    return views


def sum_steward_entry_view(view: StewardEntryView) -> float:
    parsed_cost = float(view.cost)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_cost + parsed_null_ratio


@dataclass
class StewardEntryWorkflow:
    """Moves steward entries through their life cycle and keeps a journal of what it did."""

    store: StewardEntryStore
    validator: StewardEntryValidator
    clock: Clock
    journal: list[str]
    engine: StewardEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward entry {code} not found")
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


def new_steward_entry_workflow(store: StewardEntryStore, clock: Clock, flags: Registry) -> StewardEntryWorkflow:
    return StewardEntryWorkflow(
        store=store,
        validator=default_steward_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_entry_engine(flags),
    )


def steward_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3095.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3095.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_steward_entry_code(code: str) -> str:
    """Puts a steward entry code in its canonical SE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SE-"):
        return clean
    return f"SE-{clean.replace(' ', '-')}"
