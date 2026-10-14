"""Measure cycles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureCycleStatus(StrEnum):
    """Where a measure cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasureCycle:
    """A measure cycle. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    amount: float
    visible: bool
    grace_days: int
    status: MeasureCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasureCycleStatus) -> bool:
        match self.status:
            case MeasureCycleStatus.PROPOSED:
                return next_ == MeasureCycleStatus.APPROVED
            case MeasureCycleStatus.APPROVED:
                match next_:
                    case MeasureCycleStatus.REJECTED | MeasureCycleStatus.WITHDRAWN:
                        return True
                return False
            case MeasureCycleStatus.REJECTED:
                return next_ == MeasureCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: MeasureCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.limit) * float(self.grace_days), 2)

    def copy(self) -> MeasureCycle:
        return MeasureCycle(
            code=self.code,
            name=self.name,
            limit=self.limit,
            amount=self.amount,
            visible=self.visible,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_cycle(code: str, name: str) -> MeasureCycle:
    """Starts a measure cycle in status proposed."""
    return MeasureCycle(
        code=code,
        name=name,
        limit=0,
        amount=0.0,
        visible=False,
        grace_days=0,
        status=MeasureCycleStatus.PROPOSED,
    )


class MeasureCycleRule(Protocol):
    """A rule a measure cycle must pass. Check returns its problems, or none."""

    def check(self, item: MeasureCycle) -> list[str]: ...


@dataclass
class MeasureCycleRequiredNameRule:
    message: str

    def check(self, item: MeasureCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureCycleNameLengthRule:
    max_length: int

    def check(self, item: MeasureCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureCycleRequiredCodeRule:
    message: str

    def check(self, item: MeasureCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureCycleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: MeasureCycle) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: MeasureCycle) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class MeasureCycleValidator:
    """Runs every rule of a measure cycle."""

    rules: list[MeasureCycleRule]

    def validate(self, item: MeasureCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_cycle_validator() -> MeasureCycleValidator:
    return MeasureCycleValidator(
        rules=[MeasureCycleRequiredNameRule(message="measure cycle needs this field"), MeasureCycleNameLengthRule(max_length=86400), MeasureCycleRequiredCodeRule(message="measure cycle needs an entry"), MeasureCycleGraceDaysRangeRule(min=64, max=86400), MeasureCycleAmountRangeRule(min=5.6, max=3481.3)],
    )


class MeasureCycleStore(Protocol):
    """Keeps measure cycles by code."""

    def find(self, code: str) -> MeasureCycle | None: ...

    def save(self, item: MeasureCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureCycle]: ...


@dataclass
class MemoryMeasureCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureCycle]
    order: list[str]

    def find(self, code: str) -> MeasureCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureCycle) -> None:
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

    def list(self) -> list[MeasureCycle]:
        out: list[MeasureCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_cycle_store() -> MeasureCycleStore:
    return MemoryMeasureCycleStore(items={}, order=[])


@dataclass
class CachedMeasureCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureCycleStore
    entries: dict[str, MeasureCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureCycle]:
        return self.inner.list()


def new_cached_measure_cycle_store(inner: MemoryMeasureCycleStore, ttl: int, clock: Clock) -> MeasureCycleStore:
    return CachedMeasureCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureCycleQuery:
    """Selects measure cycles. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureCycle]) -> list[MeasureCycle]:
        matched: list[MeasureCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_cycles(store: MeasureCycleStore, query: MeasureCycleQuery) -> list[MeasureCycle]:
    return query.apply(store.list())


@dataclass
class MeasureCycleView:
    """How screens and exports show a measure cycle."""

    code: str
    name_text: str
    limit_text: str
    amount: str
    visible: str
    grace_days: str
    status_label: str


def to_measure_cycle_view(item: MeasureCycle) -> MeasureCycleView:
    return MeasureCycleView(
        code=item.code,
        name_text=truncate(item.name, 120),
        limit_text=str(item.limit),
        amount=format(item.amount, ".2f"),
        visible=f"{item.visible}",
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_measure_cycle_views(items: list[MeasureCycle]) -> list[MeasureCycleView]:
    views: list[MeasureCycleView] = []
    for item in items:
        views.append(to_measure_cycle_view(item))
    return views


def sum_measure_cycle_view(view: MeasureCycleView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_amount = float(view.amount)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_limit) + parsed_amount + float(parsed_grace_days)


@dataclass
class MeasureCycleReport:
    """Totals of measure cycles by name."""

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


def build_measure_cycle_report(title: str, items: list[MeasureCycle], clock: Clock) -> MeasureCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MeasureCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureCycleCoordinator:
    """Moves measure cycles through their life cycle and keeps a journal of what it did."""

    store: MeasureCycleStore
    validator: MeasureCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_measure_cycle_coordinator(store: MeasureCycleStore, clock: Clock) -> MeasureCycleCoordinator:
    return MeasureCycleCoordinator(
        store=store,
        validator=default_measure_cycle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_measure_cycle_code(code: str) -> str:
    """Puts a measure cycle code in its canonical MC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MC-"):
        return clean
    return f"MC-{clean.replace(' ', '-')}"


def measure_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
