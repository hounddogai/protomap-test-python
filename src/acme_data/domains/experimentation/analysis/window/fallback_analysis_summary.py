"""Fallback analysis summaries: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackAnalysisSummaryStatus(StrEnum):
    """Where a fallback analysis summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackAnalysisSummary:
    """A fallback analysis summary. Its code is unique within a tenant."""

    code: str
    label: str
    window_days: int
    watermark: int
    amount: float
    schema_version: int
    budget: float
    ends_at: int
    reviewer: str
    quantity: int
    country: str
    status: FallbackAnalysisSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAnalysisSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackAnalysisSummaryStatus) -> bool:
        match self.status:
            case FallbackAnalysisSummaryStatus.PLANNED:
                return next_ == FallbackAnalysisSummaryStatus.SCHEDULED or next_ == FallbackAnalysisSummaryStatus.COMPLETED
            case FallbackAnalysisSummaryStatus.SCHEDULED:
                match next_:
                    case FallbackAnalysisSummaryStatus.CANCELLED:
                        return True
                return False
            case FallbackAnalysisSummaryStatus.IN_PROGRESS:
                match next_:
                    case FallbackAnalysisSummaryStatus.CANCELLED:
                        return True
                return False
            case FallbackAnalysisSummaryStatus.COMPLETED:
                return next_ == FallbackAnalysisSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackAnalysisSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback analysis summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(self.amount - float(self.schema_version), 2)

    def copy(self) -> FallbackAnalysisSummary:
        return FallbackAnalysisSummary(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            watermark=self.watermark,
            amount=self.amount,
            schema_version=self.schema_version,
            budget=self.budget,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            quantity=self.quantity,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_analysis_summary(code: str, label: str) -> FallbackAnalysisSummary:
    """Starts a fallback analysis summary in status planned."""
    return FallbackAnalysisSummary(
        code=code,
        label=label,
        window_days=0,
        watermark=0,
        amount=0.0,
        schema_version=0,
        budget=0.0,
        ends_at=0,
        reviewer="",
        quantity=0,
        country="",
        status=FallbackAnalysisSummaryStatus.PLANNED,
    )


class FallbackAnalysisSummaryRule(Protocol):
    """A rule a fallback analysis summary must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAnalysisSummary) -> list[str]: ...


@dataclass
class FallbackAnalysisSummaryRequiredLabelRule:
    message: str

    def check(self, item: FallbackAnalysisSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisSummaryWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAnalysisSummary) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class FallbackAnalysisSummaryCodePrefixRule:
    prefix: str

    def check(self, item: FallbackAnalysisSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackAnalysisSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackAnalysisSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class FallbackAnalysisSummaryLabelLengthRule:
    max_length: int

    def check(self, item: FallbackAnalysisSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAnalysisSummaryAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAnalysisSummary) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAnalysisSummaryValidator:
    """Runs every rule of a fallback analysis summary."""

    rules: list[FallbackAnalysisSummaryRule]

    def validate(self, item: FallbackAnalysisSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackAnalysisSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAnalysisSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_analysis_summary_validator() -> FallbackAnalysisSummaryValidator:
    return FallbackAnalysisSummaryValidator(
        rules=[FallbackAnalysisSummaryRequiredLabelRule(message="fallback analysis summary needs an entry"), FallbackAnalysisSummaryWindowDaysRangeRule(min=80, max=1000), FallbackAnalysisSummaryCodePrefixRule(prefix="Q"), FallbackAnalysisSummaryAllowedCodeRule(allowed=[]), FallbackAnalysisSummaryLabelLengthRule(max_length=1000), FallbackAnalysisSummaryAmountRangeRule(min=2.4, max=1815.7)],
    )


class FallbackAnalysisSummaryStore(Protocol):
    """Keeps fallback analysis summaries by code."""

    def find(self, code: str) -> FallbackAnalysisSummary | None: ...

    def save(self, item: FallbackAnalysisSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAnalysisSummary]: ...


@dataclass
class MemoryFallbackAnalysisSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAnalysisSummary]
    order: list[str]

    def find(self, code: str) -> FallbackAnalysisSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAnalysisSummary) -> None:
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

    def list(self) -> list[FallbackAnalysisSummary]:
        out: list[FallbackAnalysisSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_analysis_summary_store() -> FallbackAnalysisSummaryStore:
    return MemoryFallbackAnalysisSummaryStore(items={}, order=[])


@dataclass
class CachedFallbackAnalysisSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAnalysisSummaryStore
    entries: dict[str, FallbackAnalysisSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAnalysisSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAnalysisSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAnalysisSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAnalysisSummary]:
        return self.inner.list()


def new_cached_fallback_analysis_summary_store(
    inner: MemoryFallbackAnalysisSummaryStore,
    ttl: int,
    clock: Clock,
) -> FallbackAnalysisSummaryStore:
    return CachedFallbackAnalysisSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAnalysisSummaryQuery:
    """Selects fallback analysis summaries. Empty fields match all."""

    country: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAnalysisSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAnalysisSummary]) -> list[FallbackAnalysisSummary]:
        matched: list[FallbackAnalysisSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_analysis_summaries(
    store: FallbackAnalysisSummaryStore,
    query: FallbackAnalysisSummaryQuery,
) -> list[FallbackAnalysisSummary]:
    return query.apply(store.list())


@dataclass
class FallbackAnalysisSummaryDesk:
    """Moves fallback analysis summaries through their life cycle and keeps a journal of what it did."""

    store: FallbackAnalysisSummaryStore
    validator: FallbackAnalysisSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback analysis summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAnalysisSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback analysis summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAnalysisSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_analysis_summary_desk(
    store: FallbackAnalysisSummaryStore,
    clock: Clock,
) -> FallbackAnalysisSummaryDesk:
    return FallbackAnalysisSummaryDesk(
        store=store,
        validator=default_fallback_analysis_summary_validator(),
        clock=clock,
        journal=[],
    )


def fallback_analysis_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def fallback_analysis_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3936.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3936.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_analysis_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-analysis-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
