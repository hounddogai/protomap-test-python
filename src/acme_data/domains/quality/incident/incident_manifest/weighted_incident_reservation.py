"""Weighted incident reservations: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedIncidentReservationStatus(StrEnum):
    """Where a weighted incident reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedIncidentReservation:
    """The record of a weighted incident reservation and its current status."""

    code: str
    title: str
    ratio: float
    column: str
    discount: float
    locale: str
    score: float
    description: str
    maximum: float
    limit: int
    weight: float
    status: WeightedIncidentReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIncidentReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedIncidentReservationStatus) -> bool:
        match self.status:
            case WeightedIncidentReservationStatus.OPEN:
                match next_:
                    case WeightedIncidentReservationStatus.IN_REVIEW | WeightedIncidentReservationStatus.ARCHIVED:
                        return True
                return False
            case WeightedIncidentReservationStatus.IN_REVIEW:
                return next_ == WeightedIncidentReservationStatus.REOPENED or next_ == WeightedIncidentReservationStatus.ARCHIVED
            case WeightedIncidentReservationStatus.RESOLVED:
                return next_ == WeightedIncidentReservationStatus.REOPENED or next_ == WeightedIncidentReservationStatus.ARCHIVED
            case WeightedIncidentReservationStatus.REOPENED:
                return next_ == WeightedIncidentReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedIncidentReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted incident reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.discount - self.weight, 2)

    def copy(self) -> WeightedIncidentReservation:
        return WeightedIncidentReservation(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            column=self.column,
            discount=self.discount,
            locale=self.locale,
            score=self.score,
            description=self.description,
            maximum=self.maximum,
            limit=self.limit,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_incident_reservation(code: str, title: str) -> WeightedIncidentReservation:
    """Starts a weighted incident reservation in status open."""
    return WeightedIncidentReservation(
        code=code,
        title=title,
        ratio=0.0,
        column="",
        discount=0.0,
        locale="",
        score=0.0,
        description="",
        maximum=0.0,
        limit=0,
        weight=0.0,
        status=WeightedIncidentReservationStatus.OPEN,
    )


class WeightedIncidentReservationRule(Protocol):
    """A rule a weighted incident reservation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIncidentReservation) -> list[str]: ...


@dataclass
class WeightedIncidentReservationMaximumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIncidentReservation) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class WeightedIncidentReservationLocaleLengthRule:
    max_length: int

    def check(self, item: WeightedIncidentReservation) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIncidentReservationDiscountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIncidentReservation) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class WeightedIncidentReservationValidator:
    """Runs every rule of a weighted incident reservation."""

    rules: list[WeightedIncidentReservationRule]

    def validate(self, item: WeightedIncidentReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedIncidentReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIncidentReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_incident_reservation_validator() -> WeightedIncidentReservationValidator:
    return WeightedIncidentReservationValidator(
        rules=[WeightedIncidentReservationMaximumRangeRule(min=2.5, max=1976.1), WeightedIncidentReservationLocaleLengthRule(max_length=32), WeightedIncidentReservationDiscountRangeRule(min=5.9, max=2681.4)],
    )


class WeightedIncidentReservationStore(Protocol):
    """Keeps weighted incident reservations by code."""

    def find(self, code: str) -> WeightedIncidentReservation | None: ...

    def save(self, item: WeightedIncidentReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIncidentReservation]: ...


@dataclass
class MemoryWeightedIncidentReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIncidentReservation]
    order: list[str]

    def find(self, code: str) -> WeightedIncidentReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIncidentReservation) -> None:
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

    def list(self) -> list[WeightedIncidentReservation]:
        out: list[WeightedIncidentReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_incident_reservation_store() -> WeightedIncidentReservationStore:
    return MemoryWeightedIncidentReservationStore(items={}, order=[])


@dataclass
class CachedWeightedIncidentReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIncidentReservationStore
    entries: dict[str, WeightedIncidentReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIncidentReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIncidentReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIncidentReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIncidentReservation]:
        return self.inner.list()


def new_cached_weighted_incident_reservation_store(
    inner: MemoryWeightedIncidentReservationStore,
    ttl: int,
    clock: Clock,
) -> WeightedIncidentReservationStore:
    return CachedWeightedIncidentReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIncidentReservationQuery:
    """Selects weighted incident reservations. Empty fields match all."""

    locale: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIncidentReservation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIncidentReservation]) -> list[WeightedIncidentReservation]:
        matched: list[WeightedIncidentReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_incident_reservations(
    store: WeightedIncidentReservationStore,
    query: WeightedIncidentReservationQuery,
) -> list[WeightedIncidentReservation]:
    return query.apply(store.list())


@dataclass
class WeightedIncidentReservationReport:
    """Totals of weighted incident reservations by locale."""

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


def build_weighted_incident_reservation_report(
    title: str,
    items: list[WeightedIncidentReservation],
    clock: Clock,
) -> WeightedIncidentReservationReport:
    groups: dict[str, list[WeightedIncidentReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedIncidentReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return WeightedIncidentReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_incident_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_weighted_incident_reservation_code(code: str) -> str:
    """Puts a weighted incident reservation code in its canonical WIR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WIR-"):
        return clean
    return f"WIR-{clean.replace(' ', '-')}"


def weighted_incident_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
