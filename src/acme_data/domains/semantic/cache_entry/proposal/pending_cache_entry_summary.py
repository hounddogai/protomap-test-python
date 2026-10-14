"""Pending cache entry summaries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingCacheEntrySummaryStatus(StrEnum):
    """Where a pending cache entry summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingCacheEntrySummary:
    """A pending cache entry summary. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    budget: float
    locale: str
    reviewer: str
    minimum: float
    floor_value: float
    attempts: int
    priority: int
    status: PendingCacheEntrySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntrySummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntrySummaryStatus) -> bool:
        match self.status:
            case PendingCacheEntrySummaryStatus.CREATED:
                return next_ == PendingCacheEntrySummaryStatus.VALIDATED or next_ == PendingCacheEntrySummaryStatus.PUBLISHED
            case PendingCacheEntrySummaryStatus.VALIDATED:
                return next_ == PendingCacheEntrySummaryStatus.PUBLISHED or next_ == PendingCacheEntrySummaryStatus.RETIRED
            case PendingCacheEntrySummaryStatus.PUBLISHED:
                return next_ == PendingCacheEntrySummaryStatus.RETIRED
        return False

    def move_to(self, next_: PendingCacheEntrySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending cache entry summary'} {self.code}"

    def projected_value(self) -> float:
        return round(self.floor_value + self.minimum, 2)

    def copy(self) -> PendingCacheEntrySummary:
        return PendingCacheEntrySummary(
            code=self.code,
            title=self.title,
            currency=self.currency,
            budget=self.budget,
            locale=self.locale,
            reviewer=self.reviewer,
            minimum=self.minimum,
            floor_value=self.floor_value,
            attempts=self.attempts,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_cache_entry_summary(code: str, title: str) -> PendingCacheEntrySummary:
    """Starts a pending cache entry summary in status created."""
    return PendingCacheEntrySummary(
        code=code,
        title=title,
        currency="",
        budget=0.0,
        locale="",
        reviewer="",
        minimum=0.0,
        floor_value=0.0,
        attempts=0,
        priority=0,
        status=PendingCacheEntrySummaryStatus.CREATED,
    )


class PendingCacheEntrySummaryRule(Protocol):
    """A rule a pending cache entry summary must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntrySummary) -> list[str]: ...


@dataclass
class PendingCacheEntrySummaryTitleLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntrySummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntrySummaryCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntrySummary) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntrySummaryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PendingCacheEntrySummary) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class PendingCacheEntrySummaryCodePrefixRule:
    prefix: str

    def check(self, item: PendingCacheEntrySummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingCacheEntrySummaryAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: PendingCacheEntrySummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is stale"]
        return []


@dataclass
class PendingCacheEntrySummaryValidator:
    """Runs every rule of a pending cache entry summary."""

    rules: list[PendingCacheEntrySummaryRule]

    def validate(self, item: PendingCacheEntrySummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCacheEntrySummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntrySummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_summary_validator() -> PendingCacheEntrySummaryValidator:
    return PendingCacheEntrySummaryValidator(
        rules=[PendingCacheEntrySummaryTitleLengthRule(max_length=32), PendingCacheEntrySummaryCurrencyLengthRule(max_length=16), PendingCacheEntrySummaryAttemptsRangeRule(min=32, max=120), PendingCacheEntrySummaryCodePrefixRule(prefix="OPS"), PendingCacheEntrySummaryAllowedCurrencyRule(allowed=["capped", "fallback"])],
    )


class PendingCacheEntrySummaryStore(Protocol):
    """Keeps pending cache entry summaries by code."""

    def find(self, code: str) -> PendingCacheEntrySummary | None: ...

    def save(self, item: PendingCacheEntrySummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCacheEntrySummary]: ...


@dataclass
class MemoryPendingCacheEntrySummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCacheEntrySummary]
    order: list[str]

    def find(self, code: str) -> PendingCacheEntrySummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCacheEntrySummary) -> None:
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

    def list(self) -> list[PendingCacheEntrySummary]:
        out: list[PendingCacheEntrySummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cache_entry_summary_store() -> PendingCacheEntrySummaryStore:
    return MemoryPendingCacheEntrySummaryStore(items={}, order=[])


@dataclass
class CachedPendingCacheEntrySummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCacheEntrySummaryStore
    entries: dict[str, PendingCacheEntrySummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCacheEntrySummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCacheEntrySummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCacheEntrySummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCacheEntrySummary]:
        return self.inner.list()


def new_cached_pending_cache_entry_summary_store(
    inner: MemoryPendingCacheEntrySummaryStore,
    ttl: int,
    clock: Clock,
) -> PendingCacheEntrySummaryStore:
    return CachedPendingCacheEntrySummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCacheEntrySummaryQuery:
    """Selects pending cache entry summaries. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCacheEntrySummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCacheEntrySummary]) -> list[PendingCacheEntrySummary]:
        matched: list[PendingCacheEntrySummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cache_entry_summaries(
    store: PendingCacheEntrySummaryStore,
    query: PendingCacheEntrySummaryQuery,
) -> list[PendingCacheEntrySummary]:
    return query.apply(store.list())


class PendingCacheEntrySummaryAdjuster(Protocol):
    """One step of the pending cache entry summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCacheEntrySummary, value: float) -> float: ...


@dataclass
class MinimumPendingCacheEntrySummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCacheEntrySummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocalePendingCacheEntrySummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingCacheEntrySummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingCacheEntrySummaryPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: PendingCacheEntrySummary, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PendingCacheEntrySummaryEngine:
    """Runs the pending cache entry summary steps in order and keeps a trace of each."""

    steps: list[PendingCacheEntrySummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingCacheEntrySummary) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCacheEntrySummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_cache_entry_summary_engine() -> PendingCacheEntrySummaryEngine:
    return PendingCacheEntrySummaryEngine(
        steps=[MinimumPendingCacheEntrySummaryAdjuster(minimum=30.5), LocalePendingCacheEntrySummaryAdjuster(factors={"retail": 0.96}), PendingCacheEntrySummaryPriorityOffsetAdjuster(weight=0.18)],
        trace=[],
        floor=0.1,
        ceiling=47319.5,
    )


@dataclass
class PendingCacheEntrySummaryCoordinator:
    """Moves pending cache entry summaries through their life cycle and keeps a journal of what it did."""

    store: PendingCacheEntrySummaryStore
    validator: PendingCacheEntrySummaryValidator
    clock: Clock
    journal: list[str]
    engine: PendingCacheEntrySummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCacheEntrySummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCacheEntrySummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry summary {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_pending_cache_entry_summary_coordinator(
    store: PendingCacheEntrySummaryStore,
    clock: Clock,
) -> PendingCacheEntrySummaryCoordinator:
    return PendingCacheEntrySummaryCoordinator(
        store=store,
        validator=default_pending_cache_entry_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_cache_entry_summary_engine(),
    )


def pending_cache_entry_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def pending_cache_entry_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_cache_entry_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-cache-entry-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
