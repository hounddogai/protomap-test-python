"""Pending expectation rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class PendingExpectationRollupStatus(StrEnum):
    """Where a pending expectation rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingExpectationRollup:
    """A pending expectation rollup as the expectation team keeps it."""

    code: str
    title: str
    model_id: str
    revision: int
    discount: float
    quantity: int
    attempts: int
    starts_at: int
    margin: float
    status: PendingExpectationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExpectationRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingExpectationRollupStatus) -> bool:
        match self.status:
            case PendingExpectationRollupStatus.IDLE:
                return next_ == PendingExpectationRollupStatus.WARMING or next_ == PendingExpectationRollupStatus.STOPPED
            case PendingExpectationRollupStatus.WARMING:
                return next_ == PendingExpectationRollupStatus.READY or next_ == PendingExpectationRollupStatus.STOPPED
            case PendingExpectationRollupStatus.READY:
                match next_:
                    case PendingExpectationRollupStatus.STOPPED:
                        return True
                return False
            case PendingExpectationRollupStatus.DRAINING:
                match next_:
                    case PendingExpectationRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExpectationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending expectation rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.margin - self.discount, 2)

    def copy(self) -> PendingExpectationRollup:
        return PendingExpectationRollup(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            revision=self.revision,
            discount=self.discount,
            quantity=self.quantity,
            attempts=self.attempts,
            starts_at=self.starts_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_expectation_rollup(code: str, title: str) -> PendingExpectationRollup:
    """Starts a pending expectation rollup in status idle."""
    return PendingExpectationRollup(
        code=code,
        title=title,
        model_id="",
        revision=0,
        discount=0.0,
        quantity=0,
        attempts=0,
        starts_at=0,
        margin=0.0,
        status=PendingExpectationRollupStatus.IDLE,
    )


class PendingExpectationRollupRule(Protocol):
    """A rule a pending expectation rollup must pass. Check returns its problems, or none."""

    def check(self, item: PendingExpectationRollup) -> list[str]: ...


@dataclass
class PendingExpectationRollupRequiredModelIdRule:
    message: str

    def check(self, item: PendingExpectationRollup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationRollupRequiredCodeRule:
    message: str

    def check(self, item: PendingExpectationRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingExpectationRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class PendingExpectationRollupValidator:
    """Runs every rule of a pending expectation rollup."""

    rules: list[PendingExpectationRollupRule]

    def validate(self, item: PendingExpectationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingExpectationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExpectationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_expectation_rollup_validator() -> PendingExpectationRollupValidator:
    return PendingExpectationRollupValidator(
        rules=[PendingExpectationRollupRequiredModelIdRule(message="pending expectation rollup needs a value"), PendingExpectationRollupRequiredCodeRule(message="pending expectation rollup needs an entry"), PendingExpectationRollupAllowedTitleRule(allowed=["pending", "default", "regional"])],
    )


class PendingExpectationRollupStore(Protocol):
    """Keeps pending expectation rollups by code."""

    def find(self, code: str) -> PendingExpectationRollup | None: ...

    def save(self, item: PendingExpectationRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExpectationRollup]: ...


@dataclass
class MemoryPendingExpectationRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExpectationRollup]
    order: list[str]

    def find(self, code: str) -> PendingExpectationRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExpectationRollup) -> None:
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

    def list(self) -> list[PendingExpectationRollup]:
        out: list[PendingExpectationRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_expectation_rollup_store() -> PendingExpectationRollupStore:
    return MemoryPendingExpectationRollupStore(items={}, order=[])


@dataclass
class CachedPendingExpectationRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExpectationRollupStore
    entries: dict[str, PendingExpectationRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExpectationRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExpectationRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExpectationRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExpectationRollup]:
        return self.inner.list()


def new_cached_pending_expectation_rollup_store(
    inner: MemoryPendingExpectationRollupStore,
    ttl: int,
    clock: Clock,
) -> PendingExpectationRollupStore:
    return CachedPendingExpectationRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExpectationRollupQuery:
    """Selects pending expectation rollups. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExpectationRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExpectationRollup]) -> list[PendingExpectationRollup]:
        matched: list[PendingExpectationRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_expectation_rollups(
    store: PendingExpectationRollupStore,
    query: PendingExpectationRollupQuery,
) -> list[PendingExpectationRollup]:
    return query.apply(store.list())


@dataclass
class PendingExpectationRollupView:
    """How screens and exports show a pending expectation rollup."""

    code: str
    title: str
    model_id: str
    revision: str
    discount: str
    quantity_text: str
    attempts: str
    starts_at: str
    margin_text: str
    status_label: str


def to_pending_expectation_rollup_view(item: PendingExpectationRollup) -> PendingExpectationRollupView:
    return PendingExpectationRollupView(
        code=item.code,
        title=item.title,
        model_id=truncate(item.model_id, 64),
        revision=str(item.revision),
        discount=format(item.discount, ".2f"),
        quantity_text=str(item.quantity),
        attempts=str(item.attempts),
        starts_at=str(item.starts_at),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_expectation_rollup_views(
    items: list[PendingExpectationRollup],
) -> list[PendingExpectationRollupView]:
    views: list[PendingExpectationRollupView] = []
    for item in items:
        views.append(to_pending_expectation_rollup_view(item))
    return views


def sum_pending_expectation_rollup_view(view: PendingExpectationRollupView) -> float:
    parsed_revision = int(view.revision)
    parsed_discount = float(view.discount)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_revision) + parsed_discount + float(parsed_quantity)


@dataclass
class PendingExpectationRollupWorkflow:
    """Moves pending expectation rollups through their life cycle and keeps a journal of what it did."""

    store: PendingExpectationRollupStore
    validator: PendingExpectationRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingExpectationRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingExpectationRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_expectation_rollup_workflow(
    store: PendingExpectationRollupStore,
    clock: Clock,
) -> PendingExpectationRollupWorkflow:
    return PendingExpectationRollupWorkflow(
        store=store,
        validator=default_pending_expectation_rollup_validator(),
        clock=clock,
        journal=[],
    )


def pending_expectation_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_pending_expectation_rollup_code(code: str) -> str:
    """Puts a pending expectation rollup code in its canonical PER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PER-"):
        return clean
    return f"PER-{clean.replace(' ', '-')}"
