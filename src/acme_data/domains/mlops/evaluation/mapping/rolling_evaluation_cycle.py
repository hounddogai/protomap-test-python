"""Rolling evaluation cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class RollingEvaluationCycleStatus(StrEnum):
    """Where a rolling evaluation cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingEvaluationCycle:
    """The record of a rolling evaluation cycle and its current status."""

    code: str
    label: str
    model_id: str
    batch_size: int
    budget: float
    segment: str
    source: str
    status: RollingEvaluationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingEvaluationCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingEvaluationCycleStatus) -> bool:
        match self.status:
            case RollingEvaluationCycleStatus.DRAFT:
                match next_:
                    case RollingEvaluationCycleStatus.ACTIVE | RollingEvaluationCycleStatus.SUSPENDED:
                        return True
                return False
            case RollingEvaluationCycleStatus.PENDING:
                match next_:
                    case RollingEvaluationCycleStatus.ACTIVE | RollingEvaluationCycleStatus.SUSPENDED:
                        return True
                return False
            case RollingEvaluationCycleStatus.ACTIVE:
                return next_ == RollingEvaluationCycleStatus.SUSPENDED
            case RollingEvaluationCycleStatus.SUSPENDED:
                match next_:
                    case RollingEvaluationCycleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingEvaluationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling evaluation cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.budget + float(self.batch_size), 2)

    def copy(self) -> RollingEvaluationCycle:
        return RollingEvaluationCycle(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            batch_size=self.batch_size,
            budget=self.budget,
            segment=self.segment,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_evaluation_cycle(code: str, label: str) -> RollingEvaluationCycle:
    """Starts a rolling evaluation cycle in status draft."""
    return RollingEvaluationCycle(
        code=code,
        label=label,
        model_id="",
        batch_size=0,
        budget=0.0,
        segment="",
        source="",
        status=RollingEvaluationCycleStatus.DRAFT,
    )


class RollingEvaluationCycleRule(Protocol):
    """A rule a rolling evaluation cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollingEvaluationCycle) -> list[str]: ...


@dataclass
class RollingEvaluationCycleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollingEvaluationCycle) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RollingEvaluationCycleCodeLengthRule:
    max_length: int

    def check(self, item: RollingEvaluationCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingEvaluationCycleCodePrefixRule:
    prefix: str

    def check(self, item: RollingEvaluationCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingEvaluationCycleValidator:
    """Runs every rule of a rolling evaluation cycle."""

    rules: list[RollingEvaluationCycleRule]

    def validate(self, item: RollingEvaluationCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingEvaluationCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingEvaluationCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_evaluation_cycle_validator() -> RollingEvaluationCycleValidator:
    return RollingEvaluationCycleValidator(
        rules=[RollingEvaluationCycleBatchSizeRangeRule(min=32, max=64), RollingEvaluationCycleCodeLengthRule(max_length=80), RollingEvaluationCycleCodePrefixRule(prefix="REF")],
    )


class RollingEvaluationCycleStore(Protocol):
    """Keeps rolling evaluation cycles by code."""

    def find(self, code: str) -> RollingEvaluationCycle | None: ...

    def save(self, item: RollingEvaluationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingEvaluationCycle]: ...


@dataclass
class MemoryRollingEvaluationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingEvaluationCycle]
    order: list[str]

    def find(self, code: str) -> RollingEvaluationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingEvaluationCycle) -> None:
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

    def list(self) -> list[RollingEvaluationCycle]:
        out: list[RollingEvaluationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_evaluation_cycle_store() -> RollingEvaluationCycleStore:
    return MemoryRollingEvaluationCycleStore(items={}, order=[])


@dataclass
class CachedRollingEvaluationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingEvaluationCycleStore
    entries: dict[str, RollingEvaluationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingEvaluationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingEvaluationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingEvaluationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingEvaluationCycle]:
        return self.inner.list()


def new_cached_rolling_evaluation_cycle_store(
    inner: MemoryRollingEvaluationCycleStore,
    ttl: int,
    clock: Clock,
) -> RollingEvaluationCycleStore:
    return CachedRollingEvaluationCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingEvaluationCycleQuery:
    """Selects rolling evaluation cycles. Empty fields match all."""

    segment: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingEvaluationCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingEvaluationCycle]) -> list[RollingEvaluationCycle]:
        matched: list[RollingEvaluationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_evaluation_cycles(
    store: RollingEvaluationCycleStore,
    query: RollingEvaluationCycleQuery,
) -> list[RollingEvaluationCycle]:
    return query.apply(store.list())


@dataclass
class RollingEvaluationCycleView:
    """How screens and exports show a rolling evaluation cycle."""

    code: str
    label: str
    model_id: str
    batch_size: str
    budget: str
    segment: str
    source_text: str
    status_label: str


def to_rolling_evaluation_cycle_view(item: RollingEvaluationCycle) -> RollingEvaluationCycleView:
    return RollingEvaluationCycleView(
        code=truncate(item.code, 80),
        label=item.label,
        model_id=truncate(item.model_id, 80),
        batch_size=str(item.batch_size),
        budget=format(item.budget, ".2f"),
        segment=item.segment,
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_evaluation_cycle_views(items: list[RollingEvaluationCycle]) -> list[RollingEvaluationCycleView]:
    views: list[RollingEvaluationCycleView] = []
    for item in items:
        views.append(to_rolling_evaluation_cycle_view(item))
    return views


def sum_rolling_evaluation_cycle_view(view: RollingEvaluationCycleView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_budget = float(view.budget)
    return float(parsed_batch_size) + parsed_budget


@dataclass
class RollingEvaluationCycleDesk:
    """Moves rolling evaluation cycles through their life cycle and keeps a journal of what it did."""

    store: RollingEvaluationCycleStore
    validator: RollingEvaluationCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling evaluation cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingEvaluationCycleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling evaluation cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingEvaluationCycleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_rolling_evaluation_cycle_desk(
    store: RollingEvaluationCycleStore,
    clock: Clock,
) -> RollingEvaluationCycleDesk:
    return RollingEvaluationCycleDesk(
        store=store,
        validator=default_rolling_evaluation_cycle_validator(),
        clock=clock,
        journal=[],
    )


def rolling_evaluation_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def rolling_evaluation_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80308.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80308.0:
            break
        spent += amount
        accepted += 1
    return accepted
