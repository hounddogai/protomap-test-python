"""Backfill tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillTierStatus(StrEnum):
    """Where a backfill tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillTier:
    """The record of a backfill tier and its current status."""

    code: str
    name: str
    checksum: str
    model_id: str
    floor_value: float
    status: BackfillTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillTierStatus) -> bool:
        match self.status:
            case BackfillTierStatus.DRAFT:
                match next_:
                    case BackfillTierStatus.PENDING | BackfillTierStatus.SUSPENDED:
                        return True
                return False
            case BackfillTierStatus.PENDING:
                match next_:
                    case BackfillTierStatus.ACTIVE | BackfillTierStatus.CLOSED:
                        return True
                return False
            case BackfillTierStatus.ACTIVE:
                return next_ == BackfillTierStatus.CLOSED
            case BackfillTierStatus.SUSPENDED:
                match next_:
                    case BackfillTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'backfill tier'} {self.code}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> BackfillTier:
        return BackfillTier(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            model_id=self.model_id,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_tier(code: str, name: str) -> BackfillTier:
    """Starts a backfill tier in status draft."""
    return BackfillTier(
        code=code,
        name=name,
        checksum="",
        model_id="",
        floor_value=0.0,
        status=BackfillTierStatus.DRAFT,
    )


class BackfillTierRule(Protocol):
    """A rule a backfill tier must pass. Check returns its problems, or none."""

    def check(self, item: BackfillTier) -> list[str]: ...


@dataclass
class BackfillTierModelIdLengthRule:
    max_length: int

    def check(self, item: BackfillTier) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillTierFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BackfillTier) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class BackfillTierRequiredNameRule:
    message: str

    def check(self, item: BackfillTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillTierValidator:
    """Runs every rule of a backfill tier."""

    rules: list[BackfillTierRule]

    def validate(self, item: BackfillTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_tier_validator() -> BackfillTierValidator:
    return BackfillTierValidator(
        rules=[BackfillTierModelIdLengthRule(max_length=255), BackfillTierFloorValueRangeRule(min=7.4, max=4576.7), BackfillTierRequiredNameRule(message="backfill tier needs a value")],
    )


class BackfillTierStore(Protocol):
    """Keeps backfill tiers by code."""

    def find(self, code: str) -> BackfillTier | None: ...

    def save(self, item: BackfillTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillTier]: ...


@dataclass
class MemoryBackfillTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillTier]
    order: list[str]

    def find(self, code: str) -> BackfillTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillTier) -> None:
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

    def list(self) -> list[BackfillTier]:
        out: list[BackfillTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_tier_store() -> BackfillTierStore:
    return MemoryBackfillTierStore(items={}, order=[])


@dataclass
class CachedBackfillTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillTierStore
    entries: dict[str, BackfillTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillTier]:
        return self.inner.list()


def new_cached_backfill_tier_store(inner: MemoryBackfillTierStore, ttl: int, clock: Clock) -> BackfillTierStore:
    return CachedBackfillTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillTierQuery:
    """Selects backfill tiers. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillTier]) -> list[BackfillTier]:
        matched: list[BackfillTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_tiers(store: BackfillTierStore, query: BackfillTierQuery) -> list[BackfillTier]:
    return query.apply(store.list())


class BackfillTierStep(Protocol):
    """One step of the backfill tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillTier, value: float) -> float: ...


@dataclass
class TieredBackfillTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BackfillTierFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: BackfillTier, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RoundingBackfillTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BackfillTierEngine:
    """Runs the backfill tier steps in order and keeps a trace of each."""

    steps: list[BackfillTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BackfillTier) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_backfill_tier_engine() -> BackfillTierEngine:
    return BackfillTierEngine(
        steps=[TieredBackfillTierAdjuster(bounds=[1531.0, 4869.0, 8629.0, 8927.0], rates=[1.16, 0.82, 0.94, 0.8]), BackfillTierFloorValueOffsetAdjuster(weight=1.86), RoundingBackfillTierAdjuster(step=5.0)],
        trace=[],
        floor=0.5,
        ceiling=42353.0,
    )


@dataclass
class BackfillTierView:
    """How screens and exports show a backfill tier."""

    code: str
    name_text: str
    checksum: str
    model_id: str
    floor_value_text: str
    status_label: str


def to_backfill_tier_view(item: BackfillTier) -> BackfillTierView:
    return BackfillTierView(
        code=item.code,
        name_text=item.name,
        checksum=truncate(item.checksum, 80),
        model_id=item.model_id,
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_tier_views(items: list[BackfillTier]) -> list[BackfillTierView]:
    views: list[BackfillTierView] = []
    for item in items:
        views.append(to_backfill_tier_view(item))
    return views


def sum_backfill_tier_view(view: BackfillTierView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    return parsed_floor_value


@dataclass
class BackfillTierReport:
    """Totals of backfill tiers by name."""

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


def build_backfill_tier_report(title: str, items: list[BackfillTier], clock: Clock) -> BackfillTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BackfillTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillTierService:
    """Moves backfill tiers through their life cycle and keeps a journal of what it did."""

    store: BackfillTierStore
    validator: BackfillTierValidator
    clock: Clock
    journal: list[str]
    engine: BackfillTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill tier {code} not found")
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


def new_backfill_tier_service(store: BackfillTierStore, clock: Clock) -> BackfillTierService:
    return BackfillTierService(
        store=store,
        validator=default_backfill_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_tier_engine(),
    )


def backfill_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_backfill_tier_code(code: str) -> str:
    """Puts a backfill tier code in its canonical BT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BT-"):
        return clean
    return f"BT-{clean.replace(' ', '-')}"
