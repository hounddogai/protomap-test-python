"""Rolling measure entries: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.score.dimension_estimate import (
    DimensionEstimate,
    dimension_estimate_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingMeasureEntryStatus(StrEnum):
    """Where a rolling measure entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingMeasureEntry:
    """The record of a rolling measure entry and its current status."""

    code: str
    label: str
    notes: str
    quantity: int
    locale: str
    timezone: str
    partition: str
    country: str
    status: RollingMeasureEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureEntryStatus) -> bool:
        match self.status:
            case RollingMeasureEntryStatus.DRAFT:
                return next_ == RollingMeasureEntryStatus.ACTIVE or next_ == RollingMeasureEntryStatus.CLOSED
            case RollingMeasureEntryStatus.PENDING:
                return next_ == RollingMeasureEntryStatus.CLOSED
            case RollingMeasureEntryStatus.ACTIVE:
                return next_ == RollingMeasureEntryStatus.SUSPENDED or next_ == RollingMeasureEntryStatus.CLOSED
            case RollingMeasureEntryStatus.SUSPENDED:
                match next_:
                    case RollingMeasureEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMeasureEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling measure entry'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RollingMeasureEntry:
        return RollingMeasureEntry(
            code=self.code,
            label=self.label,
            notes=self.notes,
            quantity=self.quantity,
            locale=self.locale,
            timezone=self.timezone,
            partition=self.partition,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_measure_entry(code: str, label: str) -> RollingMeasureEntry:
    """Starts a rolling measure entry in status draft."""
    return RollingMeasureEntry(
        code=code,
        label=label,
        notes="",
        quantity=0,
        locale="",
        timezone="",
        partition="",
        country="",
        status=RollingMeasureEntryStatus.DRAFT,
    )


class RollingMeasureEntryRule(Protocol):
    """A rule a rolling measure entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasureEntry) -> list[str]: ...


@dataclass
class RollingMeasureEntryNotesLengthRule:
    max_length: int

    def check(self, item: RollingMeasureEntry) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureEntryLocaleLengthRule:
    max_length: int

    def check(self, item: RollingMeasureEntry) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureEntryRequiredNotesRule:
    message: str

    def check(self, item: RollingMeasureEntry) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMeasureEntryAllowedNotesRule:
    allowed: list[str]

    def check(self, item: RollingMeasureEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is blocked"]
        return []


@dataclass
class RollingMeasureEntryRequiredCodeRule:
    message: str

    def check(self, item: RollingMeasureEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMeasureEntryValidator:
    """Runs every rule of a rolling measure entry."""

    rules: list[RollingMeasureEntryRule]

    def validate(self, item: RollingMeasureEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingMeasureEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasureEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_entry_validator() -> RollingMeasureEntryValidator:
    return RollingMeasureEntryValidator(
        rules=[RollingMeasureEntryNotesLengthRule(max_length=3600), RollingMeasureEntryLocaleLengthRule(max_length=120), RollingMeasureEntryRequiredNotesRule(message="rolling measure entry needs a value"), RollingMeasureEntryAllowedNotesRule(allowed=["rolling", "default", "strict"]), RollingMeasureEntryRequiredCodeRule(message="rolling measure entry needs a value")],
    )


class RollingMeasureEntryStore(Protocol):
    """Keeps rolling measure entries by code."""

    def find(self, code: str) -> RollingMeasureEntry | None: ...

    def save(self, item: RollingMeasureEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMeasureEntry]: ...


@dataclass
class MemoryRollingMeasureEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMeasureEntry]
    order: list[str]

    def find(self, code: str) -> RollingMeasureEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMeasureEntry) -> None:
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

    def list(self) -> list[RollingMeasureEntry]:
        out: list[RollingMeasureEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_measure_entry_store() -> RollingMeasureEntryStore:
    return MemoryRollingMeasureEntryStore(items={}, order=[])


@dataclass
class CachedRollingMeasureEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMeasureEntryStore
    entries: dict[str, RollingMeasureEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMeasureEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMeasureEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMeasureEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMeasureEntry]:
        return self.inner.list()


def new_cached_rolling_measure_entry_store(
    inner: MemoryRollingMeasureEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingMeasureEntryStore:
    return CachedRollingMeasureEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMeasureEntryQuery:
    """Selects rolling measure entries. Empty fields match all."""

    locale: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMeasureEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMeasureEntry]) -> list[RollingMeasureEntry]:
        matched: list[RollingMeasureEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_measure_entries(
    store: RollingMeasureEntryStore,
    query: RollingMeasureEntryQuery,
) -> list[RollingMeasureEntry]:
    return query.apply(store.list())


class RollingMeasureEntryModifier(Protocol):
    """One step of the rolling measure entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMeasureEntry, value: float) -> float: ...


@dataclass
class FlaggedRollingMeasureEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingMeasureEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingMeasureEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMeasureEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleRollingMeasureEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RollingMeasureEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollingMeasureEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMeasureEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingMeasureEntryEngine:
    """Runs the rolling measure entry steps in order and keeps a trace of each."""

    steps: list[RollingMeasureEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingMeasureEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingMeasureEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_measure_entry_engine(flags: Registry) -> RollingMeasureEntryEngine:
    return RollingMeasureEntryEngine(
        steps=[FlaggedRollingMeasureEntryAdjuster(flags=flags, flag="rolling-measure-entry-tiered", percent=-6.0), CapRollingMeasureEntryAdjuster(cap=12102.0), LocaleRollingMeasureEntryAdjuster(factors={"south": 1.0, "online": 1.0}), MinimumRollingMeasureEntryAdjuster(minimum=16.6)],
        trace=[],
        floor=0.8,
        ceiling=38375.2,
    )


@dataclass
class RollingMeasureEntryView:
    """How screens and exports show a rolling measure entry."""

    code: str
    label: str
    notes_text: str
    quantity: str
    locale: str
    timezone: str
    partition_text: str
    country: str
    status_label: str


def to_rolling_measure_entry_view(item: RollingMeasureEntry) -> RollingMeasureEntryView:
    return RollingMeasureEntryView(
        code=item.code,
        label=item.label,
        notes_text=item.notes,
        quantity=str(item.quantity),
        locale=item.locale,
        timezone=truncate(item.timezone, 40),
        partition_text=item.partition,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_measure_entry_views(items: list[RollingMeasureEntry]) -> list[RollingMeasureEntryView]:
    views: list[RollingMeasureEntryView] = []
    for item in items:
        views.append(to_rolling_measure_entry_view(item))
    return views


def sum_rolling_measure_entry_view(view: RollingMeasureEntryView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class RollingMeasureEntryReport:
    """Totals of rolling measure entries by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rolling_measure_entry_report(
    title: str,
    items: list[RollingMeasureEntry],
    clock: Clock,
) -> RollingMeasureEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingMeasureEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingMeasureEntryManager:
    """Moves rolling measure entries through their life cycle and keeps a journal of what it did."""

    store: RollingMeasureEntryStore
    validator: RollingMeasureEntryValidator
    clock: Clock
    journal: list[str]
    engine: RollingMeasureEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMeasureEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMeasureEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure entry {code} not found")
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


def new_rolling_measure_entry_manager(
    store: RollingMeasureEntryStore,
    clock: Clock,
    flags: Registry,
) -> RollingMeasureEntryManager:
    return RollingMeasureEntryManager(
        store=store,
        validator=default_rolling_measure_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_measure_entry_engine(flags),
    )


def normalize_rolling_measure_entry_code(code: str) -> str:
    """Puts a rolling measure entry code in its canonical RME- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RME-"):
        return clean
    return f"RME-{clean.replace(' ', '-')}"


def rolling_measure_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_dimension_estimates_for_entry(items: list[DimensionEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_measure_entries_from_estimate(items: list[DimensionEstimate]) -> list[RollingMeasureEntry]:
    out: list[RollingMeasureEntry] = []
    for item in items:
        derived = new_rolling_measure_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_rolling_measure_entry(item: RollingMeasureEntry) -> float:
    return dimension_estimate_weight(4, True)
