"""Weighted cell run assignments: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_allocation.export_reservation import (
    normalize_export_reservation_code,
)
from acme_data.domains.notebooks.export_item.export_allocation.export_rollup import ExportRollup
from acme_data.domains.notebooks.parameter.review.lenient_parameter_estimate import (
    lenient_parameter_estimate_bucket,
)
from acme_data.domains.notebooks.parameter.review.regional_parameter_audit import RegionalParameterAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCellRunAssignmentStatus(StrEnum):
    """Where a weighted cell run assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedCellRunAssignment:
    """One weighted cell run assignment, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    score: float
    partition: str
    capacity: int
    discount: float
    external_ref: str
    retries: int
    status: WeightedCellRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunAssignmentStatus) -> bool:
        match self.status:
            case WeightedCellRunAssignmentStatus.OPEN:
                return next_ == WeightedCellRunAssignmentStatus.REOPENED or next_ == WeightedCellRunAssignmentStatus.ARCHIVED
            case WeightedCellRunAssignmentStatus.IN_REVIEW:
                return next_ == WeightedCellRunAssignmentStatus.RESOLVED
            case WeightedCellRunAssignmentStatus.RESOLVED:
                match next_:
                    case WeightedCellRunAssignmentStatus.REOPENED | WeightedCellRunAssignmentStatus.ARCHIVED:
                        return True
                return False
            case WeightedCellRunAssignmentStatus.REOPENED:
                match next_:
                    case WeightedCellRunAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCellRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.retries) + self.score, 2)

    def copy(self) -> WeightedCellRunAssignment:
        return WeightedCellRunAssignment(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            score=self.score,
            partition=self.partition,
            capacity=self.capacity,
            discount=self.discount,
            external_ref=self.external_ref,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_cell_run_assignment(code: str, title: str) -> WeightedCellRunAssignment:
    """Starts a weighted cell run assignment in status open."""
    return WeightedCellRunAssignment(
        code=code,
        title=title,
        threshold=0.0,
        score=0.0,
        partition="",
        capacity=0,
        discount=0.0,
        external_ref="",
        retries=0,
        status=WeightedCellRunAssignmentStatus.OPEN,
    )


class WeightedCellRunAssignmentRule(Protocol):
    """A rule a weighted cell run assignment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunAssignment) -> list[str]: ...


@dataclass
class WeightedCellRunAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCellRunAssignment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class WeightedCellRunAssignmentExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunAssignment) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunAssignmentCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCellRunAssignment) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCellRunAssignmentValidator:
    """Runs every rule of a weighted cell run assignment."""

    rules: list[WeightedCellRunAssignmentRule]

    def validate(self, item: WeightedCellRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCellRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_assignment_validator() -> WeightedCellRunAssignmentValidator:
    return WeightedCellRunAssignmentValidator(
        rules=[WeightedCellRunAssignmentScoreRangeRule(min=4.2, max=2268.9), WeightedCellRunAssignmentExternalRefLengthRule(max_length=1000), WeightedCellRunAssignmentCapacityRangeRule(min=120, max=86400)],
    )


class WeightedCellRunAssignmentStore(Protocol):
    """Keeps weighted cell run assignments by code."""

    def find(self, code: str) -> WeightedCellRunAssignment | None: ...

    def save(self, item: WeightedCellRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCellRunAssignment]: ...


@dataclass
class MemoryWeightedCellRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCellRunAssignment]
    order: list[str]

    def find(self, code: str) -> WeightedCellRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCellRunAssignment) -> None:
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

    def list(self) -> list[WeightedCellRunAssignment]:
        out: list[WeightedCellRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cell_run_assignment_store() -> WeightedCellRunAssignmentStore:
    return MemoryWeightedCellRunAssignmentStore(items={}, order=[])


@dataclass
class CachedWeightedCellRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCellRunAssignmentStore
    entries: dict[str, WeightedCellRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCellRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCellRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCellRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCellRunAssignment]:
        return self.inner.list()


def new_cached_weighted_cell_run_assignment_store(
    inner: MemoryWeightedCellRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedCellRunAssignmentStore:
    return CachedWeightedCellRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCellRunAssignmentQuery:
    """Selects weighted cell run assignments. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCellRunAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCellRunAssignment]) -> list[WeightedCellRunAssignment]:
        matched: list[WeightedCellRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cell_run_assignments(
    store: WeightedCellRunAssignmentStore,
    query: WeightedCellRunAssignmentQuery,
) -> list[WeightedCellRunAssignment]:
    return query.apply(store.list())


@dataclass
class WeightedCellRunAssignmentView:
    """How screens and exports show a weighted cell run assignment."""

    code_text: str
    title: str
    threshold: str
    score_text: str
    partition: str
    capacity: str
    discount: str
    external_ref_text: str
    retries: str
    status_label: str


def to_weighted_cell_run_assignment_view(item: WeightedCellRunAssignment) -> WeightedCellRunAssignmentView:
    return WeightedCellRunAssignmentView(
        code_text=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        score_text=format(item.score, ".2f"),
        partition=item.partition,
        capacity=str(item.capacity),
        discount=format(item.discount, ".2f"),
        external_ref_text=item.external_ref,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cell_run_assignment_views(
    items: list[WeightedCellRunAssignment],
) -> list[WeightedCellRunAssignmentView]:
    views: list[WeightedCellRunAssignmentView] = []
    for item in items:
        views.append(to_weighted_cell_run_assignment_view(item))
    return views


def sum_weighted_cell_run_assignment_view(view: WeightedCellRunAssignmentView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_score = float(view.score_text)
    parsed_capacity = int(view.capacity)
    return parsed_threshold + parsed_score + float(parsed_capacity)


@dataclass
class WeightedCellRunAssignmentReport:
    """Totals of weighted cell run assignments by title."""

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


def build_weighted_cell_run_assignment_report(
    title: str,
    items: list[WeightedCellRunAssignment],
    clock: Clock,
) -> WeightedCellRunAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCellRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedCellRunAssignmentDesk:
    """Moves weighted cell run assignments through their life cycle and keeps a journal of what it did."""

    store: WeightedCellRunAssignmentStore
    validator: WeightedCellRunAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCellRunAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCellRunAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_weighted_cell_run_assignment_desk(
    store: WeightedCellRunAssignmentStore,
    clock: Clock,
) -> WeightedCellRunAssignmentDesk:
    return WeightedCellRunAssignmentDesk(
        store=store,
        validator=default_weighted_cell_run_assignment_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_cell_run_assignment(score: float) -> str:
    """Names the band a weighted cell run assignment score falls in."""
    if score < 3.1:
        return "low"
    if score < 78.4:
        return "medium"
    if score < 89.9:
        return "high"
    return "watch"


def normalize_weighted_cell_run_assignment_code(code: str) -> str:
    """Puts a weighted cell run assignment code in its canonical WCRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCRA-"):
        return clean
    return f"WCRA-{clean.replace(' ', '-')}"


def summarize_export_rollups_for_assignment(items: list[ExportRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_weighted_cell_run_assignments_from_rollup(items: list[ExportRollup]) -> list[WeightedCellRunAssignment]:
    out: list[WeightedCellRunAssignment] = []
    for item in items:
        derived = new_weighted_cell_run_assignment(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_weighted_cell_run_assignment(item: WeightedCellRunAssignment) -> str:
    return normalize_export_reservation_code(item.code)


def summarize_regional_parameter_audits_for_assignment(items: list[RegionalParameterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_cell_run_assignments_from_audit(
    items: list[RegionalParameterAudit],
) -> list[WeightedCellRunAssignment]:
    out: list[WeightedCellRunAssignment] = []
    for item in items:
        derived = new_weighted_cell_run_assignment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_weighted_cell_run_assignment(item: WeightedCellRunAssignment) -> str:
    return lenient_parameter_estimate_bucket(item.effective_total())
