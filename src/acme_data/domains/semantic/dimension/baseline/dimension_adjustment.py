"""Dimension adjustments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class DimensionAdjustmentStatus(StrEnum):
    """Where a dimension adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionAdjustment:
    """A dimension adjustment as the dimension team keeps it."""

    code: str
    title: str
    summary: str
    freshness_hours: int
    ratio: float
    schema_version: int
    currency: str
    approved: bool
    status: DimensionAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionAdjustmentStatus) -> bool:
        match self.status:
            case DimensionAdjustmentStatus.REQUESTED:
                match next_:
                    case DimensionAdjustmentStatus.GRANTED | DimensionAdjustmentStatus.REVOKED:
                        return True
                return False
            case DimensionAdjustmentStatus.GRANTED:
                match next_:
                    case DimensionAdjustmentStatus.EXPIRED:
                        return True
                return False
            case DimensionAdjustmentStatus.REVOKED:
                return next_ == DimensionAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: DimensionAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(self.ratio * float(self.freshness_hours), 2)

    def copy(self) -> DimensionAdjustment:
        return DimensionAdjustment(
            code=self.code,
            title=self.title,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            schema_version=self.schema_version,
            currency=self.currency,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dimension_adjustment(code: str, title: str) -> DimensionAdjustment:
    """Starts a dimension adjustment in status requested."""
    return DimensionAdjustment(
        code=code,
        title=title,
        summary="",
        freshness_hours=0,
        ratio=0.0,
        schema_version=0,
        currency="",
        approved=False,
        status=DimensionAdjustmentStatus.REQUESTED,
    )


class DimensionAdjustmentRule(Protocol):
    """A rule a dimension adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DimensionAdjustment) -> list[str]: ...


@dataclass
class DimensionAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: DimensionAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: DimensionAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionAdjustmentAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: DimensionAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is expired"]
        return []


@dataclass
class DimensionAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: DimensionAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionAdjustmentRequiredCurrencyRule:
    message: str

    def check(self, item: DimensionAdjustment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionAdjustmentValidator:
    """Runs every rule of a dimension adjustment."""

    rules: list[DimensionAdjustmentRule]

    def validate(self, item: DimensionAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_adjustment_validator() -> DimensionAdjustmentValidator:
    return DimensionAdjustmentValidator(
        rules=[DimensionAdjustmentCodeLengthRule(max_length=16), DimensionAdjustmentRequiredTitleRule(message="dimension adjustment needs a value"), DimensionAdjustmentAllowedCurrencyRule(allowed=["rolling", "pending", "adaptive"]), DimensionAdjustmentRequiredCodeRule(message="dimension adjustment needs a value"), DimensionAdjustmentRequiredCurrencyRule(message="dimension adjustment needs an entry")],
    )


class DimensionAdjustmentStore(Protocol):
    """Keeps dimension adjustments by code."""

    def find(self, code: str) -> DimensionAdjustment | None: ...

    def save(self, item: DimensionAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionAdjustment]: ...


@dataclass
class MemoryDimensionAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionAdjustment]
    order: list[str]

    def find(self, code: str) -> DimensionAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionAdjustment) -> None:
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

    def list(self) -> list[DimensionAdjustment]:
        out: list[DimensionAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_adjustment_store() -> DimensionAdjustmentStore:
    return MemoryDimensionAdjustmentStore(items={}, order=[])


@dataclass
class CachedDimensionAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionAdjustmentStore
    entries: dict[str, DimensionAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionAdjustment]:
        return self.inner.list()


def new_cached_dimension_adjustment_store(
    inner: MemoryDimensionAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DimensionAdjustmentStore:
    return CachedDimensionAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionAdjustmentQuery:
    """Selects dimension adjustments. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionAdjustment]) -> list[DimensionAdjustment]:
        matched: list[DimensionAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_adjustments(
    store: DimensionAdjustmentStore,
    query: DimensionAdjustmentQuery,
) -> list[DimensionAdjustment]:
    return query.apply(store.list())


@dataclass
class DimensionAdjustmentView:
    """How screens and exports show a dimension adjustment."""

    code_text: str
    title: str
    summary: str
    freshness_hours_text: str
    ratio_text: str
    schema_version_text: str
    currency: str
    approved: str
    status_label: str


def to_dimension_adjustment_view(item: DimensionAdjustment) -> DimensionAdjustmentView:
    return DimensionAdjustmentView(
        code_text=item.code,
        title=item.title,
        summary=item.summary,
        freshness_hours_text=str(item.freshness_hours),
        ratio_text=format(item.ratio, ".2f"),
        schema_version_text=str(item.schema_version),
        currency=item.currency,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_dimension_adjustment_views(items: list[DimensionAdjustment]) -> list[DimensionAdjustmentView]:
    views: list[DimensionAdjustmentView] = []
    for item in items:
        views.append(to_dimension_adjustment_view(item))
    return views


def sum_dimension_adjustment_view(view: DimensionAdjustmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_ratio = float(view.ratio_text)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_freshness_hours) + parsed_ratio + float(parsed_schema_version)


@dataclass
class DimensionAdjustmentWorkflow:
    """Moves dimension adjustments through their life cycle and keeps a journal of what it did."""

    store: DimensionAdjustmentStore
    validator: DimensionAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_dimension_adjustment_workflow(store: DimensionAdjustmentStore, clock: Clock) -> DimensionAdjustmentWorkflow:
    return DimensionAdjustmentWorkflow(
        store=store,
        validator=default_dimension_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def dimension_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dimension_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
