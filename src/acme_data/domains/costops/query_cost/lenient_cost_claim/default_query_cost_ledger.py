"""Default query cost ledgers: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultQueryCostLedgerStatus(StrEnum):
    """Where a default query cost ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultQueryCostLedger:
    """The record of a default query cost ledger and its current status."""

    code: str
    title: str
    reviewer: str
    version: int
    segment: str
    column: str
    expires_at: int
    created_at: int
    label: str
    name: str
    status: DefaultQueryCostLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryCostLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryCostLedgerStatus) -> bool:
        match self.status:
            case DefaultQueryCostLedgerStatus.IDLE:
                return next_ == DefaultQueryCostLedgerStatus.READY or next_ == DefaultQueryCostLedgerStatus.STOPPED
            case DefaultQueryCostLedgerStatus.WARMING:
                return next_ == DefaultQueryCostLedgerStatus.STOPPED
            case DefaultQueryCostLedgerStatus.READY:
                return next_ == DefaultQueryCostLedgerStatus.STOPPED
            case DefaultQueryCostLedgerStatus.DRAINING:
                match next_:
                    case DefaultQueryCostLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQueryCostLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query cost ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'default query cost ledger'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.expires_at) + float(self.version), 2)

    def copy(self) -> DefaultQueryCostLedger:
        return DefaultQueryCostLedger(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            version=self.version,
            segment=self.segment,
            column=self.column,
            expires_at=self.expires_at,
            created_at=self.created_at,
            label=self.label,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_query_cost_ledger(code: str, title: str) -> DefaultQueryCostLedger:
    """Starts a default query cost ledger in status idle."""
    return DefaultQueryCostLedger(
        code=code,
        title=title,
        reviewer="",
        version=0,
        segment="",
        column="",
        expires_at=0,
        created_at=0,
        label="",
        name="",
        status=DefaultQueryCostLedgerStatus.IDLE,
    )


class DefaultQueryCostLedgerRule(Protocol):
    """A rule a default query cost ledger must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryCostLedger) -> list[str]: ...


@dataclass
class DefaultQueryCostLedgerSegmentLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostLedger) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostLedgerRequiredReviewerRule:
    message: str

    def check(self, item: DefaultQueryCostLedger) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryCostLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultQueryCostLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DefaultQueryCostLedgerReviewerLengthRule:
    max_length: int

    def check(self, item: DefaultQueryCostLedger) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryCostLedgerValidator:
    """Runs every rule of a default query cost ledger."""

    rules: list[DefaultQueryCostLedgerRule]

    def validate(self, item: DefaultQueryCostLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryCostLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryCostLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_cost_ledger_validator() -> DefaultQueryCostLedgerValidator:
    return DefaultQueryCostLedgerValidator(
        rules=[DefaultQueryCostLedgerSegmentLengthRule(max_length=86400), DefaultQueryCostLedgerRequiredReviewerRule(message="default query cost ledger needs this field"), DefaultQueryCostLedgerAllowedCodeRule(allowed=["pending", "scheduled", "batched"]), DefaultQueryCostLedgerReviewerLengthRule(max_length=64)],
    )


class DefaultQueryCostLedgerStore(Protocol):
    """Keeps default query cost ledgers by code."""

    def find(self, code: str) -> DefaultQueryCostLedger | None: ...

    def save(self, item: DefaultQueryCostLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryCostLedger]: ...


@dataclass
class MemoryDefaultQueryCostLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryCostLedger]
    order: list[str]

    def find(self, code: str) -> DefaultQueryCostLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryCostLedger) -> None:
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

    def list(self) -> list[DefaultQueryCostLedger]:
        out: list[DefaultQueryCostLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_cost_ledger_store() -> DefaultQueryCostLedgerStore:
    return MemoryDefaultQueryCostLedgerStore(items={}, order=[])


@dataclass
class CachedDefaultQueryCostLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryCostLedgerStore
    entries: dict[str, DefaultQueryCostLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryCostLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryCostLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryCostLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryCostLedger]:
        return self.inner.list()


def new_cached_default_query_cost_ledger_store(
    inner: MemoryDefaultQueryCostLedgerStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryCostLedgerStore:
    return CachedDefaultQueryCostLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryCostLedgerQuery:
    """Selects default query cost ledgers. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryCostLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryCostLedger]) -> list[DefaultQueryCostLedger]:
        matched: list[DefaultQueryCostLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_cost_ledgers(
    store: DefaultQueryCostLedgerStore,
    query: DefaultQueryCostLedgerQuery,
) -> list[DefaultQueryCostLedger]:
    return query.apply(store.list())


class DefaultQueryCostLedgerAdjuster(Protocol):
    """One step of the default query cost ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float: ...


@dataclass
class DefaultQueryCostLedgerExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapDefaultQueryCostLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentDefaultQueryCostLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultQueryCostLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultQueryCostLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultQueryCostLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQueryCostLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultQueryCostLedgerEngine:
    """Runs the default query cost ledger steps in order and keeps a trace of each."""

    steps: list[DefaultQueryCostLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultQueryCostLedger) -> float:
        current = item.net_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQueryCostLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_query_cost_ledger_engine() -> DefaultQueryCostLedgerEngine:
    return DefaultQueryCostLedgerEngine(
        steps=[DefaultQueryCostLedgerExpiresAtOffsetAdjuster(weight=0.05), CapDefaultQueryCostLedgerAdjuster(cap=43829.0), SegmentDefaultQueryCostLedgerAdjuster(factors={"west": 0.79, "south": 1.12}), TieredDefaultQueryCostLedgerAdjuster(bounds=[1528.0, 2036.0, 5304.0], rates=[1.18, 1.04, 1.19]), MinimumDefaultQueryCostLedgerAdjuster(minimum=11.9), RoundingDefaultQueryCostLedgerAdjuster(step=0.25)],
        trace=[],
        floor=0.0,
        ceiling=46849.5,
    )


@dataclass
class DefaultQueryCostLedgerView:
    """How screens and exports show a default query cost ledger."""

    code_text: str
    title: str
    reviewer: str
    version: str
    segment: str
    column: str
    expires_at: str
    created_at: str
    label: str
    name_text: str
    status_label: str


def to_default_query_cost_ledger_view(item: DefaultQueryCostLedger) -> DefaultQueryCostLedgerView:
    return DefaultQueryCostLedgerView(
        code_text=item.code,
        title=item.title,
        reviewer=item.reviewer,
        version=str(item.version),
        segment=truncate(item.segment, 120),
        column=truncate(item.column, 120),
        expires_at=str(item.expires_at),
        created_at=str(item.created_at),
        label=item.label,
        name_text=truncate(item.name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_cost_ledger_views(items: list[DefaultQueryCostLedger]) -> list[DefaultQueryCostLedgerView]:
    views: list[DefaultQueryCostLedgerView] = []
    for item in items:
        views.append(to_default_query_cost_ledger_view(item))
    return views


def sum_default_query_cost_ledger_view(view: DefaultQueryCostLedgerView) -> float:
    parsed_version = int(view.version)
    parsed_expires_at = int(view.expires_at)
    parsed_created_at = int(view.created_at)
    return float(parsed_version) + float(parsed_expires_at) + float(parsed_created_at)


@dataclass
class DefaultQueryCostLedgerCoordinator:
    """Moves default query cost ledgers through their life cycle and keeps a journal of what it did."""

    store: DefaultQueryCostLedgerStore
    validator: DefaultQueryCostLedgerValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQueryCostLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQueryCostLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQueryCostLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query cost ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_query_cost_ledger_coordinator(
    store: DefaultQueryCostLedgerStore,
    clock: Clock,
) -> DefaultQueryCostLedgerCoordinator:
    return DefaultQueryCostLedgerCoordinator(
        store=store,
        validator=default_default_query_cost_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_default_query_cost_ledger_engine(),
    )


def default_query_cost_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_default_query_cost_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
