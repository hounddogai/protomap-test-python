"""Warehouse credit segments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WarehouseCreditSegmentStatus(StrEnum):
    """Where a warehouse credit segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WarehouseCreditSegment:
    """One warehouse credit segment, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    budget: float
    weight: float
    row_count: int
    source: str
    discount: float
    notes: str
    minimum: float
    limit: int
    status: WarehouseCreditSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditSegmentStatus) -> bool:
        match self.status:
            case WarehouseCreditSegmentStatus.PROPOSED:
                return next_ == WarehouseCreditSegmentStatus.REJECTED or next_ == WarehouseCreditSegmentStatus.WITHDRAWN
            case WarehouseCreditSegmentStatus.APPROVED:
                return next_ == WarehouseCreditSegmentStatus.REJECTED or next_ == WarehouseCreditSegmentStatus.WITHDRAWN
            case WarehouseCreditSegmentStatus.REJECTED:
                match next_:
                    case WarehouseCreditSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(self.minimum + float(self.limit), 2)

    def copy(self) -> WarehouseCreditSegment:
        return WarehouseCreditSegment(
            code=self.code,
            name=self.name,
            currency=self.currency,
            budget=self.budget,
            weight=self.weight,
            row_count=self.row_count,
            source=self.source,
            discount=self.discount,
            notes=self.notes,
            minimum=self.minimum,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_warehouse_credit_segment(code: str, name: str) -> WarehouseCreditSegment:
    """Starts a warehouse credit segment in status proposed."""
    return WarehouseCreditSegment(
        code=code,
        name=name,
        currency="",
        budget=0.0,
        weight=0.0,
        row_count=0,
        source="",
        discount=0.0,
        notes="",
        minimum=0.0,
        limit=0,
        status=WarehouseCreditSegmentStatus.PROPOSED,
    )


class WarehouseCreditSegmentRule(Protocol):
    """A rule a warehouse credit segment must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditSegment) -> list[str]: ...


@dataclass
class WarehouseCreditSegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditSegment) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditSegmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditSegment) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditSegmentRequiredCurrencyRule:
    message: str

    def check(self, item: WarehouseCreditSegment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditSegmentValidator:
    """Runs every rule of a warehouse credit segment."""

    rules: list[WarehouseCreditSegmentRule]

    def validate(self, item: WarehouseCreditSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_segment_validator() -> WarehouseCreditSegmentValidator:
    return WarehouseCreditSegmentValidator(
        rules=[WarehouseCreditSegmentRowCountRangeRule(min=16, max=120), WarehouseCreditSegmentBudgetRangeRule(min=2.3, max=2410.7), WarehouseCreditSegmentRequiredCurrencyRule(message="warehouse credit segment needs this field")],
    )


class WarehouseCreditSegmentStore(Protocol):
    """Keeps warehouse credit segments by code."""

    def find(self, code: str) -> WarehouseCreditSegment | None: ...

    def save(self, item: WarehouseCreditSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditSegment]: ...


@dataclass
class MemoryWarehouseCreditSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditSegment]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditSegment) -> None:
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

    def list(self) -> list[WarehouseCreditSegment]:
        out: list[WarehouseCreditSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_segment_store() -> WarehouseCreditSegmentStore:
    return MemoryWarehouseCreditSegmentStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditSegmentStore
    entries: dict[str, WarehouseCreditSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditSegment]:
        return self.inner.list()


def new_cached_warehouse_credit_segment_store(
    inner: MemoryWarehouseCreditSegmentStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditSegmentStore:
    return CachedWarehouseCreditSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditSegmentQuery:
    """Selects warehouse credit segments. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditSegment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditSegment]) -> list[WarehouseCreditSegment]:
        matched: list[WarehouseCreditSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_segments(
    store: WarehouseCreditSegmentStore,
    query: WarehouseCreditSegmentQuery,
) -> list[WarehouseCreditSegment]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditSegmentView:
    """How screens and exports show a warehouse credit segment."""

    code: str
    name_text: str
    currency_text: str
    budget: str
    weight_text: str
    row_count: str
    source: str
    discount_text: str
    notes_text: str
    minimum: str
    limit: str
    status_label: str


def to_warehouse_credit_segment_view(item: WarehouseCreditSegment) -> WarehouseCreditSegmentView:
    return WarehouseCreditSegmentView(
        code=item.code,
        name_text=truncate(item.name, 120),
        currency_text=item.currency,
        budget=format(item.budget, ".2f"),
        weight_text=format(item.weight, ".2f"),
        row_count=str(item.row_count),
        source=item.source,
        discount_text=format(item.discount, ".2f"),
        notes_text=item.notes,
        minimum=format(item.minimum, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_segment_views(items: list[WarehouseCreditSegment]) -> list[WarehouseCreditSegmentView]:
    views: list[WarehouseCreditSegmentView] = []
    for item in items:
        views.append(to_warehouse_credit_segment_view(item))
    return views


def sum_warehouse_credit_segment_view(view: WarehouseCreditSegmentView) -> float:
    parsed_budget = float(view.budget)
    parsed_weight = float(view.weight_text)
    parsed_row_count = int(view.row_count)
    return parsed_budget + parsed_weight + float(parsed_row_count)


@dataclass
class WarehouseCreditSegmentService:
    """Moves warehouse credit segments through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditSegmentStore
    validator: WarehouseCreditSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditSegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditSegmentStatus.WITHDRAWN)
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


def new_warehouse_credit_segment_service(
    store: WarehouseCreditSegmentStore,
    clock: Clock,
) -> WarehouseCreditSegmentService:
    return WarehouseCreditSegmentService(
        store=store,
        validator=default_warehouse_credit_segment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_warehouse_credit_segment_code(code: str) -> str:
    """Puts a warehouse credit segment code in its canonical WCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCS-"):
        return clean
    return f"WCS-{clean.replace(' ', '-')}"


def probe_warehouse_credit_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
