"""Cursor reservations: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.quota.throttle_allocation import ThrottleAllocation
from acme_data.domains.ingestion.throttle.quota.throttle_budget import classify_throttle_budget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorReservationStatus(StrEnum):
    """Where a cursor reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CursorReservation:
    """A cursor reservation. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    name: str
    capacity: int
    revision: int
    minimum: float
    ceiling: float
    row_count: int
    status: CursorReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CursorReservationStatus) -> bool:
        match self.status:
            case CursorReservationStatus.DRAFT:
                match next_:
                    case CursorReservationStatus.SUSPENDED:
                        return True
                return False
            case CursorReservationStatus.PENDING:
                return next_ == CursorReservationStatus.CLOSED
            case CursorReservationStatus.ACTIVE:
                match next_:
                    case CursorReservationStatus.CLOSED:
                        return True
                return False
            case CursorReservationStatus.SUSPENDED:
                return next_ == CursorReservationStatus.CLOSED
        return False

    def move_to(self, next_: CursorReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(self.minimum * self.ceiling, 2)

    def copy(self) -> CursorReservation:
        return CursorReservation(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            name=self.name,
            capacity=self.capacity,
            revision=self.revision,
            minimum=self.minimum,
            ceiling=self.ceiling,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_reservation(code: str, title: str) -> CursorReservation:
    """Starts a cursor reservation in status draft."""
    return CursorReservation(
        code=code,
        title=title,
        ends_at=0,
        name="",
        capacity=0,
        revision=0,
        minimum=0.0,
        ceiling=0.0,
        row_count=0,
        status=CursorReservationStatus.DRAFT,
    )


class CursorReservationRule(Protocol):
    """A rule a cursor reservation must pass. Check returns its problems, or none."""

    def check(self, item: CursorReservation) -> list[str]: ...


@dataclass
class CursorReservationTitleLengthRule:
    max_length: int

    def check(self, item: CursorReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorReservationNameLengthRule:
    max_length: int

    def check(self, item: CursorReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorReservationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CursorReservation) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CursorReservationRequiredCodeRule:
    message: str

    def check(self, item: CursorReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorReservationRequiredNameRule:
    message: str

    def check(self, item: CursorReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorReservationAllowedNameRule:
    allowed: list[str]

    def check(self, item: CursorReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class CursorReservationValidator:
    """Runs every rule of a cursor reservation."""

    rules: list[CursorReservationRule]

    def validate(self, item: CursorReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_reservation_validator() -> CursorReservationValidator:
    return CursorReservationValidator(
        rules=[CursorReservationTitleLengthRule(max_length=120), CursorReservationNameLengthRule(max_length=16), CursorReservationEndsAtRangeRule(min=86400, max=86400), CursorReservationRequiredCodeRule(message="cursor reservation needs an entry"), CursorReservationRequiredNameRule(message="cursor reservation needs an entry"), CursorReservationAllowedNameRule(allowed=["legacy", "fallback", "manual"])],
    )


class CursorReservationStore(Protocol):
    """Keeps cursor reservations by code."""

    def find(self, code: str) -> CursorReservation | None: ...

    def save(self, item: CursorReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorReservation]: ...


@dataclass
class MemoryCursorReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorReservation]
    order: list[str]

    def find(self, code: str) -> CursorReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorReservation) -> None:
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

    def list(self) -> list[CursorReservation]:
        out: list[CursorReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_reservation_store() -> CursorReservationStore:
    return MemoryCursorReservationStore(items={}, order=[])


@dataclass
class CachedCursorReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorReservationStore
    entries: dict[str, CursorReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorReservation]:
        return self.inner.list()


def new_cached_cursor_reservation_store(
    inner: MemoryCursorReservationStore,
    ttl: int,
    clock: Clock,
) -> CursorReservationStore:
    return CachedCursorReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorReservationQuery:
    """Selects cursor reservations. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorReservation]) -> list[CursorReservation]:
        matched: list[CursorReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_reservations(
    store: CursorReservationStore,
    query: CursorReservationQuery,
) -> list[CursorReservation]:
    return query.apply(store.list())


class CursorReservationModifier(Protocol):
    """One step of the cursor reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorReservation, value: float) -> float: ...


@dataclass
class CapCursorReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCursorReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCursorReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CursorReservationRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: CursorReservation, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentCursorReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleCursorReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CursorReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CursorReservationEngine:
    """Runs the cursor reservation steps in order and keeps a trace of each."""

    steps: list[CursorReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorReservation) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CursorReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_reservation_engine() -> CursorReservationEngine:
    return CursorReservationEngine(
        steps=[CapCursorReservationAdjuster(cap=41762.0), TieredCursorReservationAdjuster(bounds=[6928.0, 8250.0], rates=[0.9, 0.92]), RoundingCursorReservationAdjuster(step=0.5), CursorReservationRowCountOffsetAdjuster(weight=1.13), PercentCursorReservationAdjuster(percent=-6.9), TitleCursorReservationAdjuster(factors={"west": 0.72, "north": 1.14, "east": 0.7})],
        trace=[],
        floor=3.1,
        ceiling=1541.2,
    )


@dataclass
class CursorReservationView:
    """How screens and exports show a cursor reservation."""

    code: str
    title_text: str
    ends_at: str
    name_text: str
    capacity_text: str
    revision_text: str
    minimum_text: str
    ceiling_text: str
    row_count: str
    status_label: str


def to_cursor_reservation_view(item: CursorReservation) -> CursorReservationView:
    return CursorReservationView(
        code=item.code,
        title_text=truncate(item.title, 80),
        ends_at=str(item.ends_at),
        name_text=item.name,
        capacity_text=str(item.capacity),
        revision_text=str(item.revision),
        minimum_text=format(item.minimum, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_reservation_views(items: list[CursorReservation]) -> list[CursorReservationView]:
    views: list[CursorReservationView] = []
    for item in items:
        views.append(to_cursor_reservation_view(item))
    return views


def sum_cursor_reservation_view(view: CursorReservationView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_capacity = int(view.capacity_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_ends_at) + float(parsed_capacity) + float(parsed_revision)


@dataclass
class CursorReservationReport:
    """Totals of cursor reservations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_cursor_reservation_report(
    title: str,
    items: list[CursorReservation],
    clock: Clock,
) -> CursorReservationReport:
    groups: dict[str, list[CursorReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return CursorReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63377.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63377.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_cursor_reservation_code(code: str) -> str:
    """Puts a cursor reservation code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def probe_cursor_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_throttle_allocations_for_reservation(items: list[ThrottleAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_cursor_reservations_from_allocation(items: list[ThrottleAllocation]) -> list[CursorReservation]:
    out: list[CursorReservation] = []
    for item in items:
        derived = new_cursor_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_cursor_reservation(item: CursorReservation) -> str:
    return classify_throttle_budget(item.effective_value())
