"""Strict access request overrides: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictAccessRequestOverrideStatus(StrEnum):
    """Where a strict access request override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictAccessRequestOverride:
    """The record of a strict access request override and its current status."""

    code: str
    name: str
    contact_email: str
    source: str
    visible: bool
    freshness_hours: int
    country: str
    status: StrictAccessRequestOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAccessRequestOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictAccessRequestOverrideStatus) -> bool:
        match self.status:
            case StrictAccessRequestOverrideStatus.DRAFT:
                return next_ == StrictAccessRequestOverrideStatus.PENDING or next_ == StrictAccessRequestOverrideStatus.ACTIVE
            case StrictAccessRequestOverrideStatus.PENDING:
                return next_ == StrictAccessRequestOverrideStatus.CLOSED
            case StrictAccessRequestOverrideStatus.ACTIVE:
                return next_ == StrictAccessRequestOverrideStatus.CLOSED
            case StrictAccessRequestOverrideStatus.SUSPENDED:
                return next_ == StrictAccessRequestOverrideStatus.CLOSED
        return False

    def move_to(self, next_: StrictAccessRequestOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict access request override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict access request override'} {self.code}"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> StrictAccessRequestOverride:
        return StrictAccessRequestOverride(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            source=self.source,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_access_request_override(code: str, name: str) -> StrictAccessRequestOverride:
    """Starts a strict access request override in status draft."""
    return StrictAccessRequestOverride(
        code=code,
        name=name,
        contact_email="",
        source="",
        visible=False,
        freshness_hours=0,
        country="",
        status=StrictAccessRequestOverrideStatus.DRAFT,
    )


class StrictAccessRequestOverrideRule(Protocol):
    """A rule a strict access request override must pass. Check returns its problems, or none."""

    def check(self, item: StrictAccessRequestOverride) -> list[str]: ...


@dataclass
class StrictAccessRequestOverrideRequiredContactEmailRule:
    message: str

    def check(self, item: StrictAccessRequestOverride) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAccessRequestOverrideRequiredSourceRule:
    message: str

    def check(self, item: StrictAccessRequestOverride) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAccessRequestOverrideContactEmailLengthRule:
    max_length: int

    def check(self, item: StrictAccessRequestOverride) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAccessRequestOverrideVisibleGuardRule:
    limit: int

    def check(self, item: StrictAccessRequestOverride) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class StrictAccessRequestOverrideValidator:
    """Runs every rule of a strict access request override."""

    rules: list[StrictAccessRequestOverrideRule]

    def validate(self, item: StrictAccessRequestOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictAccessRequestOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAccessRequestOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_access_request_override_validator() -> StrictAccessRequestOverrideValidator:
    return StrictAccessRequestOverrideValidator(
        rules=[StrictAccessRequestOverrideRequiredContactEmailRule(message="strict access request override needs an entry"), StrictAccessRequestOverrideRequiredSourceRule(message="strict access request override needs this field"), StrictAccessRequestOverrideContactEmailLengthRule(max_length=16), StrictAccessRequestOverrideVisibleGuardRule(limit=64)],
    )


class StrictAccessRequestOverrideStore(Protocol):
    """Keeps strict access request overrides by code."""

    def find(self, code: str) -> StrictAccessRequestOverride | None: ...

    def save(self, item: StrictAccessRequestOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAccessRequestOverride]: ...


@dataclass
class MemoryStrictAccessRequestOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAccessRequestOverride]
    order: list[str]

    def find(self, code: str) -> StrictAccessRequestOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAccessRequestOverride) -> None:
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

    def list(self) -> list[StrictAccessRequestOverride]:
        out: list[StrictAccessRequestOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_access_request_override_store() -> StrictAccessRequestOverrideStore:
    return MemoryStrictAccessRequestOverrideStore(items={}, order=[])


@dataclass
class CachedStrictAccessRequestOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAccessRequestOverrideStore
    entries: dict[str, StrictAccessRequestOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAccessRequestOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAccessRequestOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAccessRequestOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAccessRequestOverride]:
        return self.inner.list()


def new_cached_strict_access_request_override_store(
    inner: MemoryStrictAccessRequestOverrideStore,
    ttl: int,
    clock: Clock,
) -> StrictAccessRequestOverrideStore:
    return CachedStrictAccessRequestOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAccessRequestOverrideQuery:
    """Selects strict access request overrides. Empty fields match all."""

    source: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAccessRequestOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAccessRequestOverride]) -> list[StrictAccessRequestOverride]:
        matched: list[StrictAccessRequestOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_access_request_overrides(
    store: StrictAccessRequestOverrideStore,
    query: StrictAccessRequestOverrideQuery,
) -> list[StrictAccessRequestOverride]:
    return query.apply(store.list())


class StrictAccessRequestOverrideAdjuster(Protocol):
    """One step of the strict access request override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAccessRequestOverride, value: float) -> float: ...


@dataclass
class SourceStrictAccessRequestOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StrictAccessRequestOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictAccessRequestOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictAccessRequestOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictAccessRequestOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictAccessRequestOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictAccessRequestOverrideEngine:
    """Runs the strict access request override steps in order and keeps a trace of each."""

    steps: list[StrictAccessRequestOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictAccessRequestOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictAccessRequestOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_access_request_override_engine() -> StrictAccessRequestOverrideEngine:
    return StrictAccessRequestOverrideEngine(
        steps=[SourceStrictAccessRequestOverrideAdjuster(factors={"central": 1.05, "retail": 1.27, "online": 1.14}), CapStrictAccessRequestOverrideAdjuster(cap=17459.0), TieredStrictAccessRequestOverrideAdjuster(bounds=[91.0, 1326.0, 2302.0, 7947.0], rates=[0.89, 1.06, 0.8, 1.03])],
        trace=[],
        floor=1.6,
        ceiling=36703.2,
    )


@dataclass
class StrictAccessRequestOverrideReport:
    """Totals of strict access request overrides by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_strict_access_request_override_report(
    title: str,
    items: list[StrictAccessRequestOverride],
    clock: Clock,
) -> StrictAccessRequestOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictAccessRequestOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictAccessRequestOverrideManager:
    """Moves strict access request overrides through their life cycle and keeps a journal of what it did."""

    store: StrictAccessRequestOverrideStore
    validator: StrictAccessRequestOverrideValidator
    clock: Clock
    journal: list[str]
    engine: StrictAccessRequestOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict access request override {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictAccessRequestOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict access request override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictAccessRequestOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict access request override {code} not found")
        result = self.engine.run(item)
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


def new_strict_access_request_override_manager(
    store: StrictAccessRequestOverrideStore,
    clock: Clock,
) -> StrictAccessRequestOverrideManager:
    return StrictAccessRequestOverrideManager(
        store=store,
        validator=default_strict_access_request_override_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_access_request_override_engine(),
    )


def strict_access_request_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def strict_access_request_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83324.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83324.0:
            break
        spent += amount
        accepted += 1
    return accepted
