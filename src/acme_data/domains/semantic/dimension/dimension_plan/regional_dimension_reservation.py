"""Regional dimension reservations: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDimensionReservationStatus(StrEnum):
    """Where a regional dimension reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalDimensionReservation:
    """One regional dimension reservation, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    phone: str
    locale: str
    version: int
    budget: float
    floor_value: float
    accuracy: float
    ratio: float
    status: RegionalDimensionReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDimensionReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalDimensionReservationStatus) -> bool:
        match self.status:
            case RegionalDimensionReservationStatus.PLANNED:
                match next_:
                    case RegionalDimensionReservationStatus.SCHEDULED:
                        return True
                return False
            case RegionalDimensionReservationStatus.SCHEDULED:
                return next_ == RegionalDimensionReservationStatus.IN_PROGRESS or next_ == RegionalDimensionReservationStatus.COMPLETED
            case RegionalDimensionReservationStatus.IN_PROGRESS:
                return next_ == RegionalDimensionReservationStatus.COMPLETED
            case RegionalDimensionReservationStatus.COMPLETED:
                return next_ == RegionalDimensionReservationStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalDimensionReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional dimension reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.accuracy * self.ratio, 2)

    def copy(self) -> RegionalDimensionReservation:
        return RegionalDimensionReservation(
            code=self.code,
            title=self.title,
            unit=self.unit,
            phone=self.phone,
            locale=self.locale,
            version=self.version,
            budget=self.budget,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_dimension_reservation(code: str, title: str) -> RegionalDimensionReservation:
    """Starts a regional dimension reservation in status planned."""
    return RegionalDimensionReservation(
        code=code,
        title=title,
        unit="",
        phone="",
        locale="",
        version=0,
        budget=0.0,
        floor_value=0.0,
        accuracy=0.0,
        ratio=0.0,
        status=RegionalDimensionReservationStatus.PLANNED,
    )


class RegionalDimensionReservationRule(Protocol):
    """A rule a regional dimension reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDimensionReservation) -> list[str]: ...


@dataclass
class RegionalDimensionReservationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalDimensionReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalDimensionReservationPhoneLengthRule:
    max_length: int

    def check(self, item: RegionalDimensionReservation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDimensionReservationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDimensionReservation) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDimensionReservationRequiredCodeRule:
    message: str

    def check(self, item: RegionalDimensionReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDimensionReservationAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: RegionalDimensionReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is out of range"]
        return []


@dataclass
class RegionalDimensionReservationRequiredPhoneRule:
    message: str

    def check(self, item: RegionalDimensionReservation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDimensionReservationValidator:
    """Runs every rule of a regional dimension reservation."""

    rules: list[RegionalDimensionReservationRule]

    def validate(self, item: RegionalDimensionReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalDimensionReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDimensionReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_dimension_reservation_validator() -> RegionalDimensionReservationValidator:
    return RegionalDimensionReservationValidator(
        rules=[RegionalDimensionReservationCodePrefixRule(prefix="X"), RegionalDimensionReservationPhoneLengthRule(max_length=16), RegionalDimensionReservationAccuracyRangeRule(min=6.1, max=1426.3), RegionalDimensionReservationRequiredCodeRule(message="regional dimension reservation needs this field"), RegionalDimensionReservationAllowedLocaleRule(allowed=[]), RegionalDimensionReservationRequiredPhoneRule(message="regional dimension reservation needs this field")],
    )


class RegionalDimensionReservationStore(Protocol):
    """Keeps regional dimension reservations by code."""

    def find(self, code: str) -> RegionalDimensionReservation | None: ...

    def save(self, item: RegionalDimensionReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDimensionReservation]: ...


@dataclass
class MemoryRegionalDimensionReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDimensionReservation]
    order: list[str]

    def find(self, code: str) -> RegionalDimensionReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDimensionReservation) -> None:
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

    def list(self) -> list[RegionalDimensionReservation]:
        out: list[RegionalDimensionReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_dimension_reservation_store() -> RegionalDimensionReservationStore:
    return MemoryRegionalDimensionReservationStore(items={}, order=[])


@dataclass
class CachedRegionalDimensionReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDimensionReservationStore
    entries: dict[str, RegionalDimensionReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDimensionReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDimensionReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDimensionReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDimensionReservation]:
        return self.inner.list()


def new_cached_regional_dimension_reservation_store(
    inner: MemoryRegionalDimensionReservationStore,
    ttl: int,
    clock: Clock,
) -> RegionalDimensionReservationStore:
    return CachedRegionalDimensionReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDimensionReservationQuery:
    """Selects regional dimension reservations. Empty fields match all."""

    unit: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDimensionReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDimensionReservation]) -> list[RegionalDimensionReservation]:
        matched: list[RegionalDimensionReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_dimension_reservations(
    store: RegionalDimensionReservationStore,
    query: RegionalDimensionReservationQuery,
) -> list[RegionalDimensionReservation]:
    return query.apply(store.list())


@dataclass
class RegionalDimensionReservationView:
    """How screens and exports show a regional dimension reservation."""

    code: str
    title: str
    unit_text: str
    phone: str
    locale: str
    version_text: str
    budget: str
    floor_value: str
    accuracy: str
    ratio: str
    status_label: str


def to_regional_dimension_reservation_view(item: RegionalDimensionReservation) -> RegionalDimensionReservationView:
    return RegionalDimensionReservationView(
        code=item.code,
        title=item.title,
        unit_text=truncate(item.unit, 64),
        phone=truncate(item.phone, 80),
        locale=item.locale,
        version_text=str(item.version),
        budget=format(item.budget, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_dimension_reservation_views(
    items: list[RegionalDimensionReservation],
) -> list[RegionalDimensionReservationView]:
    views: list[RegionalDimensionReservationView] = []
    for item in items:
        views.append(to_regional_dimension_reservation_view(item))
    return views


def sum_regional_dimension_reservation_view(view: RegionalDimensionReservationView) -> float:
    parsed_version = int(view.version_text)
    parsed_budget = float(view.budget)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_version) + parsed_budget + parsed_floor_value


@dataclass
class RegionalDimensionReservationReport:
    """Totals of regional dimension reservations by unit."""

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


def build_regional_dimension_reservation_report(
    title: str,
    items: list[RegionalDimensionReservation],
    clock: Clock,
) -> RegionalDimensionReservationReport:
    groups: dict[str, list[RegionalDimensionReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalDimensionReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return RegionalDimensionReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalDimensionReservationDesk:
    """Moves regional dimension reservations through their life cycle and keeps a journal of what it did."""

    store: RegionalDimensionReservationStore
    validator: RegionalDimensionReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dimension reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDimensionReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dimension reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDimensionReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_regional_dimension_reservation_desk(
    store: RegionalDimensionReservationStore,
    clock: Clock,
) -> RegionalDimensionReservationDesk:
    return RegionalDimensionReservationDesk(
        store=store,
        validator=default_regional_dimension_reservation_validator(),
        clock=clock,
        journal=[],
    )


def classify_regional_dimension_reservation(score: float) -> str:
    """Names the band a regional dimension reservation score falls in."""
    if score < 18.1:
        return "elevated"
    if score < 58.0:
        return "critical"
    return "high"


def regional_dimension_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def regional_dimension_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51547.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51547.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_dimension_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
