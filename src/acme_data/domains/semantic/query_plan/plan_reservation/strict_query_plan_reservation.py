"""Strict query plan reservations: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.metric.lenient_measure_draft import lenient_measure_draft_bucket
from acme_data.domains.semantic.measure.metric.rolling_measure_metric import RollingMeasureMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQueryPlanReservationStatus(StrEnum):
    """Where a strict query plan reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictQueryPlanReservation:
    """A strict query plan reservation. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    sequence: int
    score: float
    status: StrictQueryPlanReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryPlanReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryPlanReservationStatus) -> bool:
        match self.status:
            case StrictQueryPlanReservationStatus.PLANNED:
                return next_ == StrictQueryPlanReservationStatus.SCHEDULED or next_ == StrictQueryPlanReservationStatus.COMPLETED
            case StrictQueryPlanReservationStatus.SCHEDULED:
                match next_:
                    case StrictQueryPlanReservationStatus.IN_PROGRESS | StrictQueryPlanReservationStatus.COMPLETED:
                        return True
                return False
            case StrictQueryPlanReservationStatus.IN_PROGRESS:
                return next_ == StrictQueryPlanReservationStatus.CANCELLED
            case StrictQueryPlanReservationStatus.COMPLETED:
                match next_:
                    case StrictQueryPlanReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictQueryPlanReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query plan reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(self.score - float(self.sequence), 2)

    def copy(self) -> StrictQueryPlanReservation:
        return StrictQueryPlanReservation(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sequence=self.sequence,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_query_plan_reservation(code: str, name: str) -> StrictQueryPlanReservation:
    """Starts a strict query plan reservation in status planned."""
    return StrictQueryPlanReservation(
        code=code,
        name=name,
        reviewer="",
        sequence=0,
        score=0.0,
        status=StrictQueryPlanReservationStatus.PLANNED,
    )


class StrictQueryPlanReservationRule(Protocol):
    """A rule a strict query plan reservation must pass. Check returns its problems, or none."""

    def check(self, item: StrictQueryPlanReservation) -> list[str]: ...


@dataclass
class StrictQueryPlanReservationNameLengthRule:
    max_length: int

    def check(self, item: StrictQueryPlanReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryPlanReservationRequiredReviewerRule:
    message: str

    def check(self, item: StrictQueryPlanReservation) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQueryPlanReservationRequiredNameRule:
    message: str

    def check(self, item: StrictQueryPlanReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQueryPlanReservationReviewerLengthRule:
    max_length: int

    def check(self, item: StrictQueryPlanReservation) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryPlanReservationScoreRangeRule:
    min: float
    max: float

    def check(self, item: StrictQueryPlanReservation) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictQueryPlanReservationCodePrefixRule:
    prefix: str

    def check(self, item: StrictQueryPlanReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictQueryPlanReservationValidator:
    """Runs every rule of a strict query plan reservation."""

    rules: list[StrictQueryPlanReservationRule]

    def validate(self, item: StrictQueryPlanReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictQueryPlanReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQueryPlanReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_query_plan_reservation_validator() -> StrictQueryPlanReservationValidator:
    return StrictQueryPlanReservationValidator(
        rules=[StrictQueryPlanReservationNameLengthRule(max_length=1000), StrictQueryPlanReservationRequiredReviewerRule(message="strict query plan reservation needs a value"), StrictQueryPlanReservationRequiredNameRule(message="strict query plan reservation needs a value"), StrictQueryPlanReservationReviewerLengthRule(max_length=255), StrictQueryPlanReservationScoreRangeRule(min=6.6, max=431.9), StrictQueryPlanReservationCodePrefixRule(prefix="ACM")],
    )


class StrictQueryPlanReservationStore(Protocol):
    """Keeps strict query plan reservations by code."""

    def find(self, code: str) -> StrictQueryPlanReservation | None: ...

    def save(self, item: StrictQueryPlanReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQueryPlanReservation]: ...


@dataclass
class MemoryStrictQueryPlanReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQueryPlanReservation]
    order: list[str]

    def find(self, code: str) -> StrictQueryPlanReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQueryPlanReservation) -> None:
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

    def list(self) -> list[StrictQueryPlanReservation]:
        out: list[StrictQueryPlanReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_query_plan_reservation_store() -> StrictQueryPlanReservationStore:
    return MemoryStrictQueryPlanReservationStore(items={}, order=[])


@dataclass
class CachedStrictQueryPlanReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQueryPlanReservationStore
    entries: dict[str, StrictQueryPlanReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQueryPlanReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQueryPlanReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQueryPlanReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQueryPlanReservation]:
        return self.inner.list()


def new_cached_strict_query_plan_reservation_store(
    inner: MemoryStrictQueryPlanReservationStore,
    ttl: int,
    clock: Clock,
) -> StrictQueryPlanReservationStore:
    return CachedStrictQueryPlanReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQueryPlanReservationQuery:
    """Selects strict query plan reservations. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQueryPlanReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQueryPlanReservation]) -> list[StrictQueryPlanReservation]:
        matched: list[StrictQueryPlanReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_query_plan_reservations(
    store: StrictQueryPlanReservationStore,
    query: StrictQueryPlanReservationQuery,
) -> list[StrictQueryPlanReservation]:
    return query.apply(store.list())


@dataclass
class StrictQueryPlanReservationView:
    """How screens and exports show a strict query plan reservation."""

    code: str
    name_text: str
    reviewer_text: str
    sequence: str
    score: str
    status_label: str


def to_strict_query_plan_reservation_view(item: StrictQueryPlanReservation) -> StrictQueryPlanReservationView:
    return StrictQueryPlanReservationView(
        code=item.code,
        name_text=item.name,
        reviewer_text=item.reviewer,
        sequence=str(item.sequence),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_query_plan_reservation_views(
    items: list[StrictQueryPlanReservation],
) -> list[StrictQueryPlanReservationView]:
    views: list[StrictQueryPlanReservationView] = []
    for item in items:
        views.append(to_strict_query_plan_reservation_view(item))
    return views


def sum_strict_query_plan_reservation_view(view: StrictQueryPlanReservationView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_score = float(view.score)
    return float(parsed_sequence) + parsed_score


@dataclass
class StrictQueryPlanReservationReport:
    """Totals of strict query plan reservations by name."""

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


def build_strict_query_plan_reservation_report(
    title: str,
    items: list[StrictQueryPlanReservation],
    clock: Clock,
) -> StrictQueryPlanReservationReport:
    groups: dict[str, list[StrictQueryPlanReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictQueryPlanReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return StrictQueryPlanReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictQueryPlanReservationManager:
    """Moves strict query plan reservations through their life cycle and keeps a journal of what it did."""

    store: StrictQueryPlanReservationStore
    validator: StrictQueryPlanReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query plan reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictQueryPlanReservationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict query plan reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictQueryPlanReservationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_strict_query_plan_reservation_manager(
    store: StrictQueryPlanReservationStore,
    clock: Clock,
) -> StrictQueryPlanReservationManager:
    return StrictQueryPlanReservationManager(
        store=store,
        validator=default_strict_query_plan_reservation_validator(),
        clock=clock,
        journal=[],
    )


def strict_query_plan_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_strict_query_plan_reservation(score: float) -> str:
    """Names the band a strict query plan reservation score falls in."""
    if score < 65.8:
        return "medium"
    if score < 71.3:
        return "minimal"
    if score < 89.5:
        return "elevated"
    return "low"


def strict_query_plan_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15538.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15538.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_measure_metrics_for_reservation(items: list[RollingMeasureMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_strict_query_plan_reservations_from_metric(
    items: list[RollingMeasureMetric],
) -> list[StrictQueryPlanReservation]:
    out: list[StrictQueryPlanReservation] = []
    for item in items:
        derived = new_strict_query_plan_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_strict_query_plan_reservation(item: StrictQueryPlanReservation) -> str:
    return lenient_measure_draft_bucket(item.projected_value())
