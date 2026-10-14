"""Fallback cell run summaries: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.agreement.lenient_parameter_request import (
    normalize_lenient_parameter_request_code,
)
from acme_data.domains.notebooks.parameter.agreement.rolling_parameter_agreement import RollingParameterAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackCellRunSummaryStatus(StrEnum):
    """Where a fallback cell run summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackCellRunSummary:
    """A fallback cell run summary as the cell run team keeps it."""

    code: str
    title: str
    minimum: float
    budget: float
    archived: bool
    source: str
    cost: float
    batch_size: int
    owner_id: str
    status: FallbackCellRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunSummaryStatus) -> bool:
        match self.status:
            case FallbackCellRunSummaryStatus.PLANNED:
                match next_:
                    case FallbackCellRunSummaryStatus.COMPLETED:
                        return True
                return False
            case FallbackCellRunSummaryStatus.SCHEDULED:
                match next_:
                    case FallbackCellRunSummaryStatus.IN_PROGRESS | FallbackCellRunSummaryStatus.COMPLETED:
                        return True
                return False
            case FallbackCellRunSummaryStatus.IN_PROGRESS:
                return next_ == FallbackCellRunSummaryStatus.CANCELLED
            case FallbackCellRunSummaryStatus.COMPLETED:
                match next_:
                    case FallbackCellRunSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCellRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(self.cost * self.budget, 2)

    def copy(self) -> FallbackCellRunSummary:
        return FallbackCellRunSummary(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            budget=self.budget,
            archived=self.archived,
            source=self.source,
            cost=self.cost,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_cell_run_summary(code: str, title: str) -> FallbackCellRunSummary:
    """Starts a fallback cell run summary in status planned."""
    return FallbackCellRunSummary(
        code=code,
        title=title,
        minimum=0.0,
        budget=0.0,
        archived=False,
        source="",
        cost=0.0,
        batch_size=0,
        owner_id="",
        status=FallbackCellRunSummaryStatus.PLANNED,
    )


class FallbackCellRunSummaryRule(Protocol):
    """A rule a fallback cell run summary must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunSummary) -> list[str]: ...


@dataclass
class FallbackCellRunSummaryTitleLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunSummaryOwnerIdLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunSummary) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunSummaryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCellRunSummary) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCellRunSummaryRequiredSourceRule:
    message: str

    def check(self, item: FallbackCellRunSummary) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCellRunSummarySourceLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunSummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunSummaryValidator:
    """Runs every rule of a fallback cell run summary."""

    rules: list[FallbackCellRunSummaryRule]

    def validate(self, item: FallbackCellRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCellRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_summary_validator() -> FallbackCellRunSummaryValidator:
    return FallbackCellRunSummaryValidator(
        rules=[FallbackCellRunSummaryTitleLengthRule(max_length=80), FallbackCellRunSummaryOwnerIdLengthRule(max_length=255), FallbackCellRunSummaryBatchSizeRangeRule(min=120, max=255), FallbackCellRunSummaryRequiredSourceRule(message="fallback cell run summary needs this field"), FallbackCellRunSummarySourceLengthRule(max_length=86400)],
    )


class FallbackCellRunSummaryStore(Protocol):
    """Keeps fallback cell run summaries by code."""

    def find(self, code: str) -> FallbackCellRunSummary | None: ...

    def save(self, item: FallbackCellRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCellRunSummary]: ...


@dataclass
class MemoryFallbackCellRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCellRunSummary]
    order: list[str]

    def find(self, code: str) -> FallbackCellRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCellRunSummary) -> None:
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

    def list(self) -> list[FallbackCellRunSummary]:
        out: list[FallbackCellRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cell_run_summary_store() -> FallbackCellRunSummaryStore:
    return MemoryFallbackCellRunSummaryStore(items={}, order=[])


@dataclass
class CachedFallbackCellRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCellRunSummaryStore
    entries: dict[str, FallbackCellRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCellRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCellRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCellRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCellRunSummary]:
        return self.inner.list()


def new_cached_fallback_cell_run_summary_store(
    inner: MemoryFallbackCellRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> FallbackCellRunSummaryStore:
    return CachedFallbackCellRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCellRunSummaryQuery:
    """Selects fallback cell run summaries. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCellRunSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCellRunSummary]) -> list[FallbackCellRunSummary]:
        matched: list[FallbackCellRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cell_run_summaries(
    store: FallbackCellRunSummaryStore,
    query: FallbackCellRunSummaryQuery,
) -> list[FallbackCellRunSummary]:
    return query.apply(store.list())


class FallbackCellRunSummaryAdjuster(Protocol):
    """One step of the fallback cell run summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCellRunSummary, value: float) -> float: ...


@dataclass
class TieredFallbackCellRunSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCellRunSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackCellRunSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCellRunSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackCellRunSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackCellRunSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackCellRunSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCellRunSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackCellRunSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackCellRunSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackCellRunSummaryEngine:
    """Runs the fallback cell run summary steps in order and keeps a trace of each."""

    steps: list[FallbackCellRunSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackCellRunSummary) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackCellRunSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_cell_run_summary_engine(flags: Registry) -> FallbackCellRunSummaryEngine:
    return FallbackCellRunSummaryEngine(
        steps=[TieredFallbackCellRunSummaryAdjuster(bounds=[74.0, 7803.0], rates=[1.1, 1.1]), CapFallbackCellRunSummaryAdjuster(cap=26406.0), MinimumFallbackCellRunSummaryAdjuster(minimum=42.9), FlaggedFallbackCellRunSummaryAdjuster(flags=flags, flag="fallback-cell-run-summary-capped", percent=9.6), PercentFallbackCellRunSummaryAdjuster(percent=-12.5)],
        trace=[],
        floor=1.1,
        ceiling=79752.1,
    )


@dataclass
class FallbackCellRunSummaryService:
    """Moves fallback cell run summaries through their life cycle and keeps a journal of what it did."""

    store: FallbackCellRunSummaryStore
    validator: FallbackCellRunSummaryValidator
    clock: Clock
    journal: list[str]
    engine: FallbackCellRunSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCellRunSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCellRunSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run summary {code} not found")
        result = self.engine.run(item)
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


def new_fallback_cell_run_summary_service(
    store: FallbackCellRunSummaryStore,
    clock: Clock,
    flags: Registry,
) -> FallbackCellRunSummaryService:
    return FallbackCellRunSummaryService(
        store=store,
        validator=default_fallback_cell_run_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_cell_run_summary_engine(flags),
    )


def fallback_cell_run_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def fallback_cell_run_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78689.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78689.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_parameter_agreements_for_summary(items: list[RollingParameterAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_fallback_cell_run_summaries_from_agreement(
    items: list[RollingParameterAgreement],
) -> list[FallbackCellRunSummary]:
    out: list[FallbackCellRunSummary] = []
    for item in items:
        derived = new_fallback_cell_run_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_fallback_cell_run_summary(item: FallbackCellRunSummary) -> str:
    return normalize_lenient_parameter_request_code(item.code)
