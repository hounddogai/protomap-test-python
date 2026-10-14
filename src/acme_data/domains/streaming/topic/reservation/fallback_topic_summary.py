"""Fallback topic summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTopicSummaryStatus(StrEnum):
    """Where a fallback topic summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackTopicSummary:
    """A fallback topic summary. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    budget: float
    notes: str
    grace_days: int
    capacity: int
    status: FallbackTopicSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTopicSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackTopicSummaryStatus) -> bool:
        match self.status:
            case FallbackTopicSummaryStatus.DRAFT:
                return next_ == FallbackTopicSummaryStatus.ACTIVE or next_ == FallbackTopicSummaryStatus.CLOSED
            case FallbackTopicSummaryStatus.PENDING:
                match next_:
                    case FallbackTopicSummaryStatus.SUSPENDED | FallbackTopicSummaryStatus.CLOSED:
                        return True
                return False
            case FallbackTopicSummaryStatus.ACTIVE:
                match next_:
                    case FallbackTopicSummaryStatus.SUSPENDED:
                        return True
                return False
            case FallbackTopicSummaryStatus.SUSPENDED:
                return next_ == FallbackTopicSummaryStatus.CLOSED
        return False

    def move_to(self, next_: FallbackTopicSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback topic summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_volume(self) -> float:
        return round(self.budget * float(self.capacity), 2)

    def copy(self) -> FallbackTopicSummary:
        return FallbackTopicSummary(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            budget=self.budget,
            notes=self.notes,
            grace_days=self.grace_days,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_topic_summary(code: str, name: str) -> FallbackTopicSummary:
    """Starts a fallback topic summary in status draft."""
    return FallbackTopicSummary(
        code=code,
        name=name,
        created_at=0,
        budget=0.0,
        notes="",
        grace_days=0,
        capacity=0,
        status=FallbackTopicSummaryStatus.DRAFT,
    )


class FallbackTopicSummaryRule(Protocol):
    """A rule a fallback topic summary must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTopicSummary) -> list[str]: ...


@dataclass
class FallbackTopicSummaryCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackTopicSummary) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FallbackTopicSummaryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackTopicSummary) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class FallbackTopicSummaryCodePrefixRule:
    prefix: str

    def check(self, item: FallbackTopicSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackTopicSummaryValidator:
    """Runs every rule of a fallback topic summary."""

    rules: list[FallbackTopicSummaryRule]

    def validate(self, item: FallbackTopicSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackTopicSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTopicSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_topic_summary_validator() -> FallbackTopicSummaryValidator:
    return FallbackTopicSummaryValidator(
        rules=[FallbackTopicSummaryCreatedAtRangeRule(min=64, max=86400), FallbackTopicSummaryGraceDaysRangeRule(min=32, max=3600), FallbackTopicSummaryCodePrefixRule(prefix="REF")],
    )


class FallbackTopicSummaryStore(Protocol):
    """Keeps fallback topic summaries by code."""

    def find(self, code: str) -> FallbackTopicSummary | None: ...

    def save(self, item: FallbackTopicSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTopicSummary]: ...


@dataclass
class MemoryFallbackTopicSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTopicSummary]
    order: list[str]

    def find(self, code: str) -> FallbackTopicSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTopicSummary) -> None:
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

    def list(self) -> list[FallbackTopicSummary]:
        out: list[FallbackTopicSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_topic_summary_store() -> FallbackTopicSummaryStore:
    return MemoryFallbackTopicSummaryStore(items={}, order=[])


@dataclass
class CachedFallbackTopicSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTopicSummaryStore
    entries: dict[str, FallbackTopicSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTopicSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTopicSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTopicSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTopicSummary]:
        return self.inner.list()


def new_cached_fallback_topic_summary_store(
    inner: MemoryFallbackTopicSummaryStore,
    ttl: int,
    clock: Clock,
) -> FallbackTopicSummaryStore:
    return CachedFallbackTopicSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTopicSummaryQuery:
    """Selects fallback topic summaries. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTopicSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTopicSummary]) -> list[FallbackTopicSummary]:
        matched: list[FallbackTopicSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_topic_summaries(
    store: FallbackTopicSummaryStore,
    query: FallbackTopicSummaryQuery,
) -> list[FallbackTopicSummary]:
    return query.apply(store.list())


class FallbackTopicSummaryFactor(Protocol):
    """One step of the fallback topic summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackTopicSummary, value: float) -> float: ...


@dataclass
class CapFallbackTopicSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackTopicSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameFallbackTopicSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackTopicSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackTopicSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackTopicSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackTopicSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackTopicSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackTopicSummaryEngine:
    """Runs the fallback topic summary steps in order and keeps a trace of each."""

    steps: list[FallbackTopicSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackTopicSummary) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[FallbackTopicSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_topic_summary_engine() -> FallbackTopicSummaryEngine:
    return FallbackTopicSummaryEngine(
        steps=[CapFallbackTopicSummaryAdjuster(cap=26937.0), NameFallbackTopicSummaryAdjuster(factors={"south": 0.92}), TieredFallbackTopicSummaryAdjuster(bounds=[2501.0, 7694.0, 8367.0], rates=[1.18, 0.98, 1.15]), MinimumFallbackTopicSummaryAdjuster(minimum=15.5)],
        trace=[],
        floor=1.3,
        ceiling=55586.1,
    )


@dataclass
class FallbackTopicSummaryReport:
    """Totals of fallback topic summaries by name."""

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


def build_fallback_topic_summary_report(
    title: str,
    items: list[FallbackTopicSummary],
    clock: Clock,
) -> FallbackTopicSummaryReport:
    groups: dict[str, list[FallbackTopicSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackTopicSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return FallbackTopicSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackTopicSummaryManager:
    """Moves fallback topic summaries through their life cycle and keeps a journal of what it did."""

    store: FallbackTopicSummaryStore
    validator: FallbackTopicSummaryValidator
    clock: Clock
    journal: list[str]
    engine: FallbackTopicSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback topic summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackTopicSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback topic summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackTopicSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback topic summary {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_topic_summary_manager(
    store: FallbackTopicSummaryStore,
    clock: Clock,
) -> FallbackTopicSummaryManager:
    return FallbackTopicSummaryManager(
        store=store,
        validator=default_fallback_topic_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_topic_summary_engine(),
    )


def merge_fallback_topic_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_topic_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
