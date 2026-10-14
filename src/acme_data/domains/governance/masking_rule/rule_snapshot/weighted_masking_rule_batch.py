"""Weighted masking rule batches: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedMaskingRuleBatchStatus(StrEnum):
    """Where a weighted masking rule batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedMaskingRuleBatch:
    """A weighted masking rule batch as the masking rule team keeps it."""

    code: str
    label: str
    rate: float
    budget: float
    external_ref: str
    retries: int
    cost: float
    quantity: int
    status: WeightedMaskingRuleBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMaskingRuleBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedMaskingRuleBatchStatus) -> bool:
        match self.status:
            case WeightedMaskingRuleBatchStatus.DRAFT:
                match next_:
                    case WeightedMaskingRuleBatchStatus.PENDING:
                        return True
                return False
            case WeightedMaskingRuleBatchStatus.PENDING:
                match next_:
                    case WeightedMaskingRuleBatchStatus.ACTIVE | WeightedMaskingRuleBatchStatus.SUSPENDED:
                        return True
                return False
            case WeightedMaskingRuleBatchStatus.ACTIVE:
                return next_ == WeightedMaskingRuleBatchStatus.SUSPENDED
            case WeightedMaskingRuleBatchStatus.SUSPENDED:
                return next_ == WeightedMaskingRuleBatchStatus.CLOSED
        return False

    def move_to(self, next_: WeightedMaskingRuleBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted masking rule batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.retries) + self.budget, 2)

    def copy(self) -> WeightedMaskingRuleBatch:
        return WeightedMaskingRuleBatch(
            code=self.code,
            label=self.label,
            rate=self.rate,
            budget=self.budget,
            external_ref=self.external_ref,
            retries=self.retries,
            cost=self.cost,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_masking_rule_batch(code: str, label: str) -> WeightedMaskingRuleBatch:
    """Starts a weighted masking rule batch in status draft."""
    return WeightedMaskingRuleBatch(
        code=code,
        label=label,
        rate=0.0,
        budget=0.0,
        external_ref="",
        retries=0,
        cost=0.0,
        quantity=0,
        status=WeightedMaskingRuleBatchStatus.DRAFT,
    )


class WeightedMaskingRuleBatchStore(Protocol):
    """Keeps weighted masking rule batches by code."""

    def find(self, code: str) -> WeightedMaskingRuleBatch | None: ...

    def save(self, item: WeightedMaskingRuleBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMaskingRuleBatch]: ...


@dataclass
class MemoryWeightedMaskingRuleBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMaskingRuleBatch]
    order: list[str]

    def find(self, code: str) -> WeightedMaskingRuleBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMaskingRuleBatch) -> None:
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

    def list(self) -> list[WeightedMaskingRuleBatch]:
        out: list[WeightedMaskingRuleBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_masking_rule_batch_store() -> WeightedMaskingRuleBatchStore:
    return MemoryWeightedMaskingRuleBatchStore(items={}, order=[])


@dataclass
class CachedWeightedMaskingRuleBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMaskingRuleBatchStore
    entries: dict[str, WeightedMaskingRuleBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMaskingRuleBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMaskingRuleBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMaskingRuleBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMaskingRuleBatch]:
        return self.inner.list()


def new_cached_weighted_masking_rule_batch_store(
    inner: MemoryWeightedMaskingRuleBatchStore,
    ttl: int,
    clock: Clock,
) -> WeightedMaskingRuleBatchStore:
    return CachedWeightedMaskingRuleBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMaskingRuleBatchQuery:
    """Selects weighted masking rule batches. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMaskingRuleBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMaskingRuleBatch]) -> list[WeightedMaskingRuleBatch]:
        matched: list[WeightedMaskingRuleBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_masking_rule_batches(
    store: WeightedMaskingRuleBatchStore,
    query: WeightedMaskingRuleBatchQuery,
) -> list[WeightedMaskingRuleBatch]:
    return query.apply(store.list())


class WeightedMaskingRuleBatchStep(Protocol):
    """One step of the weighted masking rule batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedMaskingRuleBatch, value: float) -> float: ...


@dataclass
class TieredWeightedMaskingRuleBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedMaskingRuleBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedMaskingRuleBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedMaskingRuleBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedMaskingRuleBatchRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: WeightedMaskingRuleBatch, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedWeightedMaskingRuleBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedMaskingRuleBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedMaskingRuleBatchEngine:
    """Runs the weighted masking rule batch steps in order and keeps a trace of each."""

    steps: list[WeightedMaskingRuleBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedMaskingRuleBatch) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[WeightedMaskingRuleBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_masking_rule_batch_engine(flags: Registry) -> WeightedMaskingRuleBatchEngine:
    return WeightedMaskingRuleBatchEngine(
        steps=[TieredWeightedMaskingRuleBatchAdjuster(bounds=[2635.0, 8526.0], rates=[0.96, 0.84]), CapWeightedMaskingRuleBatchAdjuster(cap=30954.0), WeightedMaskingRuleBatchRetriesOffsetAdjuster(weight=1.15), FlaggedWeightedMaskingRuleBatchAdjuster(flags=flags, flag="weighted-masking-rule-batch-capped", percent=7.8)],
        trace=[],
        floor=3.7,
        ceiling=27322.1,
    )


@dataclass
class WeightedMaskingRuleBatchReport:
    """Totals of weighted masking rule batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_masking_rule_batch_report(
    title: str,
    items: list[WeightedMaskingRuleBatch],
    clock: Clock,
) -> WeightedMaskingRuleBatchReport:
    groups: dict[str, list[WeightedMaskingRuleBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedMaskingRuleBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return WeightedMaskingRuleBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_masking_rule_batch(score: float) -> str:
    """Names the band a weighted masking rule batch score falls in."""
    if score < 6.7:
        return "medium"
    if score < 13.4:
        return "high"
    if score < 65.6:
        return "ok"
    return "low"


def weighted_masking_rule_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_weighted_masking_rule_batch_code(code: str) -> str:
    """Puts a weighted masking rule batch code in its canonical WMRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WMRB-"):
        return clean
    return f"WMRB-{clean.replace(' ', '-')}"


def weighted_masking_rule_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13501.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13501.0:
            break
        spent += amount
        accepted += 1
    return accepted
