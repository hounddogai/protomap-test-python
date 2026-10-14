"""Fallback budget assignments: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackBudgetAssignmentStatus(StrEnum):
    """Where a fallback budget assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackBudgetAssignment:
    """A fallback budget assignment as the budget team keeps it."""

    code: str
    label: str
    watermark: int
    maximum: float
    external_ref: str
    status: FallbackBudgetAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBudgetAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackBudgetAssignmentStatus) -> bool:
        match self.status:
            case FallbackBudgetAssignmentStatus.PLANNED:
                return next_ == FallbackBudgetAssignmentStatus.SCHEDULED or next_ == FallbackBudgetAssignmentStatus.IN_PROGRESS
            case FallbackBudgetAssignmentStatus.SCHEDULED:
                match next_:
                    case FallbackBudgetAssignmentStatus.COMPLETED | FallbackBudgetAssignmentStatus.CANCELLED:
                        return True
                return False
            case FallbackBudgetAssignmentStatus.IN_PROGRESS:
                match next_:
                    case FallbackBudgetAssignmentStatus.COMPLETED:
                        return True
                return False
            case FallbackBudgetAssignmentStatus.COMPLETED:
                match next_:
                    case FallbackBudgetAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBudgetAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback budget assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(self.maximum * float(self.watermark), 2)

    def copy(self) -> FallbackBudgetAssignment:
        return FallbackBudgetAssignment(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            maximum=self.maximum,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_budget_assignment(code: str, label: str) -> FallbackBudgetAssignment:
    """Starts a fallback budget assignment in status planned."""
    return FallbackBudgetAssignment(
        code=code,
        label=label,
        watermark=0,
        maximum=0.0,
        external_ref="",
        status=FallbackBudgetAssignmentStatus.PLANNED,
    )


class FallbackBudgetAssignmentRule(Protocol):
    """A rule a fallback budget assignment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBudgetAssignment) -> list[str]: ...


@dataclass
class FallbackBudgetAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: FallbackBudgetAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBudgetAssignmentExternalRefLengthRule:
    max_length: int

    def check(self, item: FallbackBudgetAssignment) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBudgetAssignmentWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBudgetAssignment) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBudgetAssignmentRequiredLabelRule:
    message: str

    def check(self, item: FallbackBudgetAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBudgetAssignmentValidator:
    """Runs every rule of a fallback budget assignment."""

    rules: list[FallbackBudgetAssignmentRule]

    def validate(self, item: FallbackBudgetAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackBudgetAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBudgetAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_budget_assignment_validator() -> FallbackBudgetAssignmentValidator:
    return FallbackBudgetAssignmentValidator(
        rules=[FallbackBudgetAssignmentLabelLengthRule(max_length=86400), FallbackBudgetAssignmentExternalRefLengthRule(max_length=64), FallbackBudgetAssignmentWatermarkRangeRule(min=64, max=3600), FallbackBudgetAssignmentRequiredLabelRule(message="fallback budget assignment needs an entry")],
    )


class FallbackBudgetAssignmentStore(Protocol):
    """Keeps fallback budget assignments by code."""

    def find(self, code: str) -> FallbackBudgetAssignment | None: ...

    def save(self, item: FallbackBudgetAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackBudgetAssignment]: ...


@dataclass
class MemoryFallbackBudgetAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackBudgetAssignment]
    order: list[str]

    def find(self, code: str) -> FallbackBudgetAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackBudgetAssignment) -> None:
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

    def list(self) -> list[FallbackBudgetAssignment]:
        out: list[FallbackBudgetAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_budget_assignment_store() -> FallbackBudgetAssignmentStore:
    return MemoryFallbackBudgetAssignmentStore(items={}, order=[])


@dataclass
class CachedFallbackBudgetAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackBudgetAssignmentStore
    entries: dict[str, FallbackBudgetAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackBudgetAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackBudgetAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackBudgetAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackBudgetAssignment]:
        return self.inner.list()


def new_cached_fallback_budget_assignment_store(
    inner: MemoryFallbackBudgetAssignmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackBudgetAssignmentStore:
    return CachedFallbackBudgetAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackBudgetAssignmentQuery:
    """Selects fallback budget assignments. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackBudgetAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackBudgetAssignment]) -> list[FallbackBudgetAssignment]:
        matched: list[FallbackBudgetAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_budget_assignments(
    store: FallbackBudgetAssignmentStore,
    query: FallbackBudgetAssignmentQuery,
) -> list[FallbackBudgetAssignment]:
    return query.apply(store.list())


@dataclass
class FallbackBudgetAssignmentView:
    """How screens and exports show a fallback budget assignment."""

    code: str
    label_text: str
    watermark: str
    maximum_text: str
    external_ref: str
    status_label: str


def to_fallback_budget_assignment_view(item: FallbackBudgetAssignment) -> FallbackBudgetAssignmentView:
    return FallbackBudgetAssignmentView(
        code=item.code,
        label_text=item.label,
        watermark=str(item.watermark),
        maximum_text=format(item.maximum, ".2f"),
        external_ref=truncate(item.external_ref, 40),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_budget_assignment_views(
    items: list[FallbackBudgetAssignment],
) -> list[FallbackBudgetAssignmentView]:
    views: list[FallbackBudgetAssignmentView] = []
    for item in items:
        views.append(to_fallback_budget_assignment_view(item))
    return views


def sum_fallback_budget_assignment_view(view: FallbackBudgetAssignmentView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_watermark) + parsed_maximum


@dataclass
class FallbackBudgetAssignmentReport:
    """Totals of fallback budget assignments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_budget_assignment_report(
    title: str,
    items: list[FallbackBudgetAssignment],
    clock: Clock,
) -> FallbackBudgetAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackBudgetAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackBudgetAssignmentWorkflow:
    """Moves fallback budget assignments through their life cycle and keeps a journal of what it did."""

    store: FallbackBudgetAssignmentStore
    validator: FallbackBudgetAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback budget assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackBudgetAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback budget assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackBudgetAssignmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_fallback_budget_assignment_workflow(
    store: FallbackBudgetAssignmentStore,
    clock: Clock,
) -> FallbackBudgetAssignmentWorkflow:
    return FallbackBudgetAssignmentWorkflow(
        store=store,
        validator=default_fallback_budget_assignment_validator(),
        clock=clock,
        journal=[],
    )


def fallback_budget_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_budget_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_budget_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94580.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94580.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_budget_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
