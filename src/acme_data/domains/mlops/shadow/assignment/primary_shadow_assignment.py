"""Primary shadow assignments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryShadowAssignmentStatus(StrEnum):
    """Where a primary shadow assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryShadowAssignment:
    """A primary shadow assignment. Its code is unique within a tenant."""

    code: str
    title: str
    unit: str
    watermark: int
    column: str
    amount: float
    quantity: int
    bytes_scanned: int
    status: PrimaryShadowAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryShadowAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryShadowAssignmentStatus) -> bool:
        match self.status:
            case PrimaryShadowAssignmentStatus.PLANNED:
                return next_ == PrimaryShadowAssignmentStatus.IN_PROGRESS
            case PrimaryShadowAssignmentStatus.SCHEDULED:
                match next_:
                    case PrimaryShadowAssignmentStatus.IN_PROGRESS:
                        return True
                return False
            case PrimaryShadowAssignmentStatus.IN_PROGRESS:
                return next_ == PrimaryShadowAssignmentStatus.COMPLETED or next_ == PrimaryShadowAssignmentStatus.CANCELLED
            case PrimaryShadowAssignmentStatus.COMPLETED:
                match next_:
                    case PrimaryShadowAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryShadowAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary shadow assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) - float(self.watermark), 2)

    def copy(self) -> PrimaryShadowAssignment:
        return PrimaryShadowAssignment(
            code=self.code,
            title=self.title,
            unit=self.unit,
            watermark=self.watermark,
            column=self.column,
            amount=self.amount,
            quantity=self.quantity,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_shadow_assignment(code: str, title: str) -> PrimaryShadowAssignment:
    """Starts a primary shadow assignment in status planned."""
    return PrimaryShadowAssignment(
        code=code,
        title=title,
        unit="",
        watermark=0,
        column="",
        amount=0.0,
        quantity=0,
        bytes_scanned=0,
        status=PrimaryShadowAssignmentStatus.PLANNED,
    )


class PrimaryShadowAssignmentRule(Protocol):
    """A rule a primary shadow assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryShadowAssignment) -> list[str]: ...


@dataclass
class PrimaryShadowAssignmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryShadowAssignment) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryShadowAssignmentRequiredTitleRule:
    message: str

    def check(self, item: PrimaryShadowAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowAssignmentUnitLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowAssignment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowAssignmentValidator:
    """Runs every rule of a primary shadow assignment."""

    rules: list[PrimaryShadowAssignmentRule]

    def validate(self, item: PrimaryShadowAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryShadowAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryShadowAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_shadow_assignment_validator() -> PrimaryShadowAssignmentValidator:
    return PrimaryShadowAssignmentValidator(
        rules=[PrimaryShadowAssignmentAmountRangeRule(min=4.6, max=2376.5), PrimaryShadowAssignmentRequiredTitleRule(message="primary shadow assignment needs an entry"), PrimaryShadowAssignmentUnitLengthRule(max_length=3600)],
    )


class PrimaryShadowAssignmentStore(Protocol):
    """Keeps primary shadow assignments by code."""

    def find(self, code: str) -> PrimaryShadowAssignment | None: ...

    def save(self, item: PrimaryShadowAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryShadowAssignment]: ...


@dataclass
class MemoryPrimaryShadowAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryShadowAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryShadowAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryShadowAssignment) -> None:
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

    def list(self) -> list[PrimaryShadowAssignment]:
        out: list[PrimaryShadowAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_shadow_assignment_store() -> PrimaryShadowAssignmentStore:
    return MemoryPrimaryShadowAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryShadowAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryShadowAssignmentStore
    entries: dict[str, PrimaryShadowAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryShadowAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryShadowAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryShadowAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryShadowAssignment]:
        return self.inner.list()


def new_cached_primary_shadow_assignment_store(
    inner: MemoryPrimaryShadowAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryShadowAssignmentStore:
    return CachedPrimaryShadowAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryShadowAssignmentQuery:
    """Selects primary shadow assignments. Empty fields match all."""

    unit: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryShadowAssignment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryShadowAssignment]) -> list[PrimaryShadowAssignment]:
        matched: list[PrimaryShadowAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_shadow_assignments(
    store: PrimaryShadowAssignmentStore,
    query: PrimaryShadowAssignmentQuery,
) -> list[PrimaryShadowAssignment]:
    return query.apply(store.list())


@dataclass
class PrimaryShadowAssignmentView:
    """How screens and exports show a primary shadow assignment."""

    code: str
    title: str
    unit: str
    watermark: str
    column: str
    amount_text: str
    quantity_text: str
    bytes_scanned: str
    status_label: str


def to_primary_shadow_assignment_view(item: PrimaryShadowAssignment) -> PrimaryShadowAssignmentView:
    return PrimaryShadowAssignmentView(
        code=truncate(item.code, 120),
        title=item.title,
        unit=item.unit,
        watermark=str(item.watermark),
        column=item.column,
        amount_text=format(item.amount, ".2f"),
        quantity_text=str(item.quantity),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_primary_shadow_assignment_views(items: list[PrimaryShadowAssignment]) -> list[PrimaryShadowAssignmentView]:
    views: list[PrimaryShadowAssignmentView] = []
    for item in items:
        views.append(to_primary_shadow_assignment_view(item))
    return views


def sum_primary_shadow_assignment_view(view: PrimaryShadowAssignmentView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_amount = float(view.amount_text)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_watermark) + parsed_amount + float(parsed_quantity)


@dataclass
class PrimaryShadowAssignmentCoordinator:
    """Moves primary shadow assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryShadowAssignmentStore
    validator: PrimaryShadowAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryShadowAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryShadowAssignmentStatus.CANCELLED)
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


def new_primary_shadow_assignment_coordinator(
    store: PrimaryShadowAssignmentStore,
    clock: Clock,
) -> PrimaryShadowAssignmentCoordinator:
    return PrimaryShadowAssignmentCoordinator(
        store=store,
        validator=default_primary_shadow_assignment_validator(),
        clock=clock,
        journal=[],
    )


def probe_primary_shadow_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-shadow-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_shadow_assignment(score: float) -> str:
    """Names the band a primary shadow assignment score falls in."""
    if score < 23.8:
        return "critical"
    if score < 43.2:
        return "medium"
    if score < 63.2:
        return "elevated"
    if score < 84.8:
        return "low"
    return "minimal"


def primary_shadow_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61130.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61130.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_shadow_assignment_code(code: str) -> str:
    """Puts a primary shadow assignment code in its canonical PSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSA-"):
        return clean
    return f"PSA-{clean.replace(' ', '-')}"
