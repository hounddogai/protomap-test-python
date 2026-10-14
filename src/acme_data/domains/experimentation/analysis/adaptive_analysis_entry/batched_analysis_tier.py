"""Batched analysis tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedAnalysisTierStatus(StrEnum):
    """Where a batched analysis tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedAnalysisTier:
    """The record of a batched analysis tier and its current status."""

    code: str
    title: str
    country: str
    minimum: float
    owner_team: str
    watermark: int
    external_ref: str
    capacity: int
    checksum: str
    rate: float
    status: BatchedAnalysisTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAnalysisTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedAnalysisTierStatus) -> bool:
        match self.status:
            case BatchedAnalysisTierStatus.PLANNED:
                match next_:
                    case BatchedAnalysisTierStatus.IN_PROGRESS | BatchedAnalysisTierStatus.COMPLETED:
                        return True
                return False
            case BatchedAnalysisTierStatus.SCHEDULED:
                return next_ == BatchedAnalysisTierStatus.CANCELLED
            case BatchedAnalysisTierStatus.IN_PROGRESS:
                return next_ == BatchedAnalysisTierStatus.COMPLETED or next_ == BatchedAnalysisTierStatus.CANCELLED
            case BatchedAnalysisTierStatus.COMPLETED:
                return next_ == BatchedAnalysisTierStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedAnalysisTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched analysis tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched analysis tier'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.watermark) + self.rate, 2)

    def copy(self) -> BatchedAnalysisTier:
        return BatchedAnalysisTier(
            code=self.code,
            title=self.title,
            country=self.country,
            minimum=self.minimum,
            owner_team=self.owner_team,
            watermark=self.watermark,
            external_ref=self.external_ref,
            capacity=self.capacity,
            checksum=self.checksum,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_analysis_tier(code: str, title: str) -> BatchedAnalysisTier:
    """Starts a batched analysis tier in status planned."""
    return BatchedAnalysisTier(
        code=code,
        title=title,
        country="",
        minimum=0.0,
        owner_team="",
        watermark=0,
        external_ref="",
        capacity=0,
        checksum="",
        rate=0.0,
        status=BatchedAnalysisTierStatus.PLANNED,
    )


class BatchedAnalysisTierRule(Protocol):
    """A rule a batched analysis tier must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAnalysisTier) -> list[str]: ...


@dataclass
class BatchedAnalysisTierTitleLengthRule:
    max_length: int

    def check(self, item: BatchedAnalysisTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAnalysisTierCountryLengthRule:
    max_length: int

    def check(self, item: BatchedAnalysisTier) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAnalysisTierRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAnalysisTier) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAnalysisTierRequiredTitleRule:
    message: str

    def check(self, item: BatchedAnalysisTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAnalysisTierValidator:
    """Runs every rule of a batched analysis tier."""

    rules: list[BatchedAnalysisTierRule]

    def validate(self, item: BatchedAnalysisTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedAnalysisTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAnalysisTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_analysis_tier_validator() -> BatchedAnalysisTierValidator:
    return BatchedAnalysisTierValidator(
        rules=[BatchedAnalysisTierTitleLengthRule(max_length=16), BatchedAnalysisTierCountryLengthRule(max_length=255), BatchedAnalysisTierRateRangeRule(min=2.9, max=4782.1), BatchedAnalysisTierRequiredTitleRule(message="batched analysis tier needs an entry")],
    )


class BatchedAnalysisTierStore(Protocol):
    """Keeps batched analysis tiers by code."""

    def find(self, code: str) -> BatchedAnalysisTier | None: ...

    def save(self, item: BatchedAnalysisTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAnalysisTier]: ...


@dataclass
class MemoryBatchedAnalysisTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAnalysisTier]
    order: list[str]

    def find(self, code: str) -> BatchedAnalysisTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAnalysisTier) -> None:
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

    def list(self) -> list[BatchedAnalysisTier]:
        out: list[BatchedAnalysisTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_analysis_tier_store() -> BatchedAnalysisTierStore:
    return MemoryBatchedAnalysisTierStore(items={}, order=[])


@dataclass
class CachedBatchedAnalysisTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAnalysisTierStore
    entries: dict[str, BatchedAnalysisTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAnalysisTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAnalysisTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAnalysisTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAnalysisTier]:
        return self.inner.list()


def new_cached_batched_analysis_tier_store(
    inner: MemoryBatchedAnalysisTierStore,
    ttl: int,
    clock: Clock,
) -> BatchedAnalysisTierStore:
    return CachedBatchedAnalysisTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAnalysisTierQuery:
    """Selects batched analysis tiers. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAnalysisTier) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAnalysisTier]) -> list[BatchedAnalysisTier]:
        matched: list[BatchedAnalysisTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_analysis_tiers(
    store: BatchedAnalysisTierStore,
    query: BatchedAnalysisTierQuery,
) -> list[BatchedAnalysisTier]:
    return query.apply(store.list())


class BatchedAnalysisTierStep(Protocol):
    """One step of the batched analysis tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAnalysisTier, value: float) -> float: ...


@dataclass
class MinimumBatchedAnalysisTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedAnalysisTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedAnalysisTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedAnalysisTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedAnalysisTierWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: BatchedAnalysisTier, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class BatchedAnalysisTierEngine:
    """Runs the batched analysis tier steps in order and keeps a trace of each."""

    steps: list[BatchedAnalysisTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedAnalysisTier) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAnalysisTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_analysis_tier_engine() -> BatchedAnalysisTierEngine:
    return BatchedAnalysisTierEngine(
        steps=[MinimumBatchedAnalysisTierAdjuster(minimum=3.7), TieredBatchedAnalysisTierAdjuster(bounds=[2770.0, 5354.0, 7833.0, 9454.0], rates=[1.15, 1.02, 1.14, 1.19]), BatchedAnalysisTierWatermarkOffsetAdjuster(weight=0.04)],
        trace=[],
        floor=1.1,
        ceiling=28996.1,
    )


@dataclass
class BatchedAnalysisTierView:
    """How screens and exports show a batched analysis tier."""

    code: str
    title: str
    country: str
    minimum: str
    owner_team_text: str
    watermark: str
    external_ref: str
    capacity: str
    checksum: str
    rate_text: str
    status_label: str


def to_batched_analysis_tier_view(item: BatchedAnalysisTier) -> BatchedAnalysisTierView:
    return BatchedAnalysisTierView(
        code=item.code,
        title=truncate(item.title, 64),
        country=truncate(item.country, 120),
        minimum=format(item.minimum, ".2f"),
        owner_team_text=item.owner_team,
        watermark=str(item.watermark),
        external_ref=item.external_ref,
        capacity=str(item.capacity),
        checksum=item.checksum,
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_analysis_tier_views(items: list[BatchedAnalysisTier]) -> list[BatchedAnalysisTierView]:
    views: list[BatchedAnalysisTierView] = []
    for item in items:
        views.append(to_batched_analysis_tier_view(item))
    return views


def sum_batched_analysis_tier_view(view: BatchedAnalysisTierView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_watermark = int(view.watermark)
    parsed_capacity = int(view.capacity)
    return parsed_minimum + float(parsed_watermark) + float(parsed_capacity)


@dataclass
class BatchedAnalysisTierReport:
    """Totals of batched analysis tiers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_batched_analysis_tier_report(
    title: str,
    items: list[BatchedAnalysisTier],
    clock: Clock,
) -> BatchedAnalysisTierReport:
    groups: dict[str, list[BatchedAnalysisTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedAnalysisTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return BatchedAnalysisTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedAnalysisTierCoordinator:
    """Moves batched analysis tiers through their life cycle and keeps a journal of what it did."""

    store: BatchedAnalysisTierStore
    validator: BatchedAnalysisTierValidator
    clock: Clock
    journal: list[str]
    engine: BatchedAnalysisTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched analysis tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedAnalysisTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched analysis tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedAnalysisTierStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched analysis tier {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_analysis_tier_coordinator(
    store: BatchedAnalysisTierStore,
    clock: Clock,
) -> BatchedAnalysisTierCoordinator:
    return BatchedAnalysisTierCoordinator(
        store=store,
        validator=default_batched_analysis_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_analysis_tier_engine(),
    )


def merge_batched_analysis_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_analysis_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
