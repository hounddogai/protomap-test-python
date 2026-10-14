"""Strict metric reservations: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMetricReservationStatus(StrEnum):
    """Where a strict metric reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictMetricReservation:
    """One strict metric reservation, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    revision: int
    external_ref: str
    status: StrictMetricReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricReservationStatus) -> bool:
        match self.status:
            case StrictMetricReservationStatus.PLANNED:
                match next_:
                    case StrictMetricReservationStatus.IN_PROGRESS:
                        return True
                return False
            case StrictMetricReservationStatus.SCHEDULED:
                match next_:
                    case StrictMetricReservationStatus.COMPLETED:
                        return True
                return False
            case StrictMetricReservationStatus.IN_PROGRESS:
                match next_:
                    case StrictMetricReservationStatus.CANCELLED:
                        return True
                return False
            case StrictMetricReservationStatus.COMPLETED:
                return next_ == StrictMetricReservationStatus.CANCELLED
        return False

    def move_to(self, next_: StrictMetricReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(self.margin * float(self.revision), 2)

    def copy(self) -> StrictMetricReservation:
        return StrictMetricReservation(
            code=self.code,
            name=self.name,
            margin=self.margin,
            revision=self.revision,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_metric_reservation(code: str, name: str) -> StrictMetricReservation:
    """Starts a strict metric reservation in status planned."""
    return StrictMetricReservation(
        code=code,
        name=name,
        margin=0.0,
        revision=0,
        external_ref="",
        status=StrictMetricReservationStatus.PLANNED,
    )


class StrictMetricReservationRule(Protocol):
    """A rule a strict metric reservation must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricReservation) -> list[str]: ...


@dataclass
class StrictMetricReservationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictMetricReservation) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMetricReservationNameLengthRule:
    max_length: int

    def check(self, item: StrictMetricReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricReservationRequiredNameRule:
    message: str

    def check(self, item: StrictMetricReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMetricReservationCodeLengthRule:
    max_length: int

    def check(self, item: StrictMetricReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricReservationRequiredExternalRefRule:
    message: str

    def check(self, item: StrictMetricReservation) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMetricReservationValidator:
    """Runs every rule of a strict metric reservation."""

    rules: list[StrictMetricReservationRule]

    def validate(self, item: StrictMetricReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMetricReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_reservation_validator() -> StrictMetricReservationValidator:
    return StrictMetricReservationValidator(
        rules=[StrictMetricReservationRevisionRangeRule(min=16, max=16), StrictMetricReservationNameLengthRule(max_length=86400), StrictMetricReservationRequiredNameRule(message="strict metric reservation needs an entry"), StrictMetricReservationCodeLengthRule(max_length=3600), StrictMetricReservationRequiredExternalRefRule(message="strict metric reservation needs an entry")],
    )


class StrictMetricReservationStore(Protocol):
    """Keeps strict metric reservations by code."""

    def find(self, code: str) -> StrictMetricReservation | None: ...

    def save(self, item: StrictMetricReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricReservation]: ...


@dataclass
class MemoryStrictMetricReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricReservation]
    order: list[str]

    def find(self, code: str) -> StrictMetricReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricReservation) -> None:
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

    def list(self) -> list[StrictMetricReservation]:
        out: list[StrictMetricReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_reservation_store() -> StrictMetricReservationStore:
    return MemoryStrictMetricReservationStore(items={}, order=[])


@dataclass
class CachedStrictMetricReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricReservationStore
    entries: dict[str, StrictMetricReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricReservation]:
        return self.inner.list()


def new_cached_strict_metric_reservation_store(
    inner: MemoryStrictMetricReservationStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricReservationStore:
    return CachedStrictMetricReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMetricReservationQuery:
    """Selects strict metric reservations. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricReservation]) -> list[StrictMetricReservation]:
        matched: list[StrictMetricReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_reservations(
    store: StrictMetricReservationStore,
    query: StrictMetricReservationQuery,
) -> list[StrictMetricReservation]:
    return query.apply(store.list())


@dataclass
class StrictMetricReservationView:
    """How screens and exports show a strict metric reservation."""

    code: str
    name: str
    margin: str
    revision_text: str
    external_ref: str
    status_label: str


def to_strict_metric_reservation_view(item: StrictMetricReservation) -> StrictMetricReservationView:
    return StrictMetricReservationView(
        code=item.code,
        name=item.name,
        margin=format(item.margin, ".2f"),
        revision_text=str(item.revision),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_strict_metric_reservation_views(items: list[StrictMetricReservation]) -> list[StrictMetricReservationView]:
    views: list[StrictMetricReservationView] = []
    for item in items:
        views.append(to_strict_metric_reservation_view(item))
    return views


def sum_strict_metric_reservation_view(view: StrictMetricReservationView) -> float:
    parsed_margin = float(view.margin)
    parsed_revision = int(view.revision_text)
    return parsed_margin + float(parsed_revision)


@dataclass
class StrictMetricReservationReport:
    """Totals of strict metric reservations by name."""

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


def build_strict_metric_reservation_report(
    title: str,
    items: list[StrictMetricReservation],
    clock: Clock,
) -> StrictMetricReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictMetricReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_metric_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98032.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98032.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_metric_reservation(score: float) -> str:
    """Names the band a strict metric reservation score falls in."""
    if score < 19.6:
        return "medium"
    if score < 77.4:
        return "minimal"
    return "ok"


def strict_metric_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_metric_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
