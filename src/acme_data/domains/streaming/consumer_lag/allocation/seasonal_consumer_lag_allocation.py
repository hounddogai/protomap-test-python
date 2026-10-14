"""Seasonal consumer lag allocations: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.slot.regional_consumer_lag_segment import (
    classify_regional_consumer_lag_segment,
)
from acme_data.domains.streaming.consumer_lag.slot.seasonal_consumer_lag_claim import SeasonalConsumerLagClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalConsumerLagAllocationStatus(StrEnum):
    """Where a seasonal consumer lag allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalConsumerLagAllocation:
    """The record of a seasonal consumer lag allocation and its current status."""

    code: str
    title: str
    version: int
    checksum: str
    budget: float
    retries: int
    status: SeasonalConsumerLagAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagAllocationStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagAllocationStatus.OPEN:
                return next_ == SeasonalConsumerLagAllocationStatus.REOPENED
            case SeasonalConsumerLagAllocationStatus.IN_REVIEW:
                match next_:
                    case SeasonalConsumerLagAllocationStatus.ARCHIVED:
                        return True
                return False
            case SeasonalConsumerLagAllocationStatus.RESOLVED:
                return next_ == SeasonalConsumerLagAllocationStatus.REOPENED or next_ == SeasonalConsumerLagAllocationStatus.ARCHIVED
            case SeasonalConsumerLagAllocationStatus.REOPENED:
                return next_ == SeasonalConsumerLagAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalConsumerLagAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(self.budget + float(self.retries), 2)

    def copy(self) -> SeasonalConsumerLagAllocation:
        return SeasonalConsumerLagAllocation(
            code=self.code,
            title=self.title,
            version=self.version,
            checksum=self.checksum,
            budget=self.budget,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_consumer_lag_allocation(code: str, title: str) -> SeasonalConsumerLagAllocation:
    """Starts a seasonal consumer lag allocation in status open."""
    return SeasonalConsumerLagAllocation(
        code=code,
        title=title,
        version=0,
        checksum="",
        budget=0.0,
        retries=0,
        status=SeasonalConsumerLagAllocationStatus.OPEN,
    )


class SeasonalConsumerLagAllocationRule(Protocol):
    """A rule a seasonal consumer lag allocation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]: ...


@dataclass
class SeasonalConsumerLagAllocationRequiredChecksumRule:
    message: str

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagAllocationRequiredCodeRule:
    message: str

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagAllocationCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalConsumerLagAllocationRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConsumerLagAllocationCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagAllocationChecksumLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagAllocationValidator:
    """Runs every rule of a seasonal consumer lag allocation."""

    rules: list[SeasonalConsumerLagAllocationRule]

    def validate(self, item: SeasonalConsumerLagAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConsumerLagAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsumerLagAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consumer_lag_allocation_validator() -> SeasonalConsumerLagAllocationValidator:
    return SeasonalConsumerLagAllocationValidator(
        rules=[SeasonalConsumerLagAllocationRequiredChecksumRule(message="seasonal consumer lag allocation needs an entry"), SeasonalConsumerLagAllocationRequiredCodeRule(message="seasonal consumer lag allocation needs a value"), SeasonalConsumerLagAllocationCodePrefixRule(prefix="ACM"), SeasonalConsumerLagAllocationRetriesRangeRule(min=80, max=3600), SeasonalConsumerLagAllocationCodeLengthRule(max_length=64), SeasonalConsumerLagAllocationChecksumLengthRule(max_length=80)],
    )


class SeasonalConsumerLagAllocationStore(Protocol):
    """Keeps seasonal consumer lag allocations by code."""

    def find(self, code: str) -> SeasonalConsumerLagAllocation | None: ...

    def save(self, item: SeasonalConsumerLagAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsumerLagAllocation]: ...


@dataclass
class MemorySeasonalConsumerLagAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsumerLagAllocation]
    order: list[str]

    def find(self, code: str) -> SeasonalConsumerLagAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsumerLagAllocation) -> None:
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

    def list(self) -> list[SeasonalConsumerLagAllocation]:
        out: list[SeasonalConsumerLagAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consumer_lag_allocation_store() -> SeasonalConsumerLagAllocationStore:
    return MemorySeasonalConsumerLagAllocationStore(items={}, order=[])


@dataclass
class CachedSeasonalConsumerLagAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsumerLagAllocationStore
    entries: dict[str, SeasonalConsumerLagAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsumerLagAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsumerLagAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsumerLagAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsumerLagAllocation]:
        return self.inner.list()


def new_cached_seasonal_consumer_lag_allocation_store(
    inner: MemorySeasonalConsumerLagAllocationStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsumerLagAllocationStore:
    return CachedSeasonalConsumerLagAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsumerLagAllocationQuery:
    """Selects seasonal consumer lag allocations. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsumerLagAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsumerLagAllocation]) -> list[SeasonalConsumerLagAllocation]:
        matched: list[SeasonalConsumerLagAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consumer_lag_allocations(
    store: SeasonalConsumerLagAllocationStore,
    query: SeasonalConsumerLagAllocationQuery,
) -> list[SeasonalConsumerLagAllocation]:
    return query.apply(store.list())


class SeasonalConsumerLagAllocationFactor(Protocol):
    """One step of the seasonal consumer lag allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsumerLagAllocation, value: float) -> float: ...


@dataclass
class PercentSeasonalConsumerLagAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConsumerLagAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSeasonalConsumerLagAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalConsumerLagAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalConsumerLagAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalConsumerLagAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalConsumerLagAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalConsumerLagAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalConsumerLagAllocationEngine:
    """Runs the seasonal consumer lag allocation steps in order and keeps a trace of each."""

    steps: list[SeasonalConsumerLagAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalConsumerLagAllocation) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[SeasonalConsumerLagAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_consumer_lag_allocation_engine() -> SeasonalConsumerLagAllocationEngine:
    return SeasonalConsumerLagAllocationEngine(
        steps=[PercentSeasonalConsumerLagAllocationAdjuster(percent=10.6), TitleSeasonalConsumerLagAllocationAdjuster(factors={"west": 0.93, "south": 0.99, "east": 1.28}), TieredSeasonalConsumerLagAllocationAdjuster(bounds=[1746.0, 3114.0, 7378.0], rates=[0.81, 1.02, 1.03]), MinimumSeasonalConsumerLagAllocationAdjuster(minimum=10.7)],
        trace=[],
        floor=0.9,
        ceiling=1970.3,
    )


@dataclass
class SeasonalConsumerLagAllocationView:
    """How screens and exports show a seasonal consumer lag allocation."""

    code: str
    title_text: str
    version: str
    checksum_text: str
    budget: str
    retries_text: str
    status_label: str


def to_seasonal_consumer_lag_allocation_view(
    item: SeasonalConsumerLagAllocation,
) -> SeasonalConsumerLagAllocationView:
    return SeasonalConsumerLagAllocationView(
        code=item.code,
        title_text=truncate(item.title, 80),
        version=str(item.version),
        checksum_text=item.checksum,
        budget=format(item.budget, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_consumer_lag_allocation_views(
    items: list[SeasonalConsumerLagAllocation],
) -> list[SeasonalConsumerLagAllocationView]:
    views: list[SeasonalConsumerLagAllocationView] = []
    for item in items:
        views.append(to_seasonal_consumer_lag_allocation_view(item))
    return views


def sum_seasonal_consumer_lag_allocation_view(view: SeasonalConsumerLagAllocationView) -> float:
    parsed_version = int(view.version)
    parsed_budget = float(view.budget)
    parsed_retries = int(view.retries_text)
    return float(parsed_version) + parsed_budget + float(parsed_retries)


@dataclass
class SeasonalConsumerLagAllocationReport:
    """Totals of seasonal consumer lag allocations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_seasonal_consumer_lag_allocation_report(
    title: str,
    items: list[SeasonalConsumerLagAllocation],
    clock: Clock,
) -> SeasonalConsumerLagAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalConsumerLagAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalConsumerLagAllocationWorkflow:
    """Moves seasonal consumer lag allocations through their life cycle and keeps a journal of what it did."""

    store: SeasonalConsumerLagAllocationStore
    validator: SeasonalConsumerLagAllocationValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalConsumerLagAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal consumer lag allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalConsumerLagAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal consumer lag allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalConsumerLagAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal consumer lag allocation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_seasonal_consumer_lag_allocation_workflow(
    store: SeasonalConsumerLagAllocationStore,
    clock: Clock,
) -> SeasonalConsumerLagAllocationWorkflow:
    return SeasonalConsumerLagAllocationWorkflow(
        store=store,
        validator=default_seasonal_consumer_lag_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_consumer_lag_allocation_engine(),
    )


def seasonal_consumer_lag_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_seasonal_consumer_lag_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_seasonal_consumer_lag_claims_for_allocation(
    items: list[SeasonalConsumerLagClaim],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_seasonal_consumer_lag_allocations_from_claim(
    items: list[SeasonalConsumerLagClaim],
) -> list[SeasonalConsumerLagAllocation]:
    out: list[SeasonalConsumerLagAllocation] = []
    for item in items:
        derived = new_seasonal_consumer_lag_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_seasonal_consumer_lag_allocation(item: SeasonalConsumerLagAllocation) -> str:
    return classify_regional_consumer_lag_segment(item.adjusted_value())
