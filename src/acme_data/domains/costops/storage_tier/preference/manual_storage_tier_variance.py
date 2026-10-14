"""Manual storage tier variances: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.snapshot.query_cost_snapshot import normalize_query_cost_snapshot_code
from acme_data.domains.costops.query_cost.snapshot.scheduled_query_cost_estimate import ScheduledQueryCostEstimate
from acme_data.domains.costops.storage_tier.tier_review.capped_storage_tier_manifest import (
    capped_storage_tier_manifest_weight,
)
from acme_data.domains.costops.storage_tier.tier_review.seasonal_storage_tier_review import (
    SeasonalStorageTierReview,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualStorageTierVarianceStatus(StrEnum):
    """Where a manual storage tier variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualStorageTierVariance:
    """A manual storage tier variance as the storage tier team keeps it."""

    code: str
    name: str
    discount: float
    tags: list[str]
    channel: str
    priority: int
    notes: str
    cost: float
    status: ManualStorageTierVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualStorageTierVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualStorageTierVarianceStatus) -> bool:
        match self.status:
            case ManualStorageTierVarianceStatus.OPEN:
                match next_:
                    case ManualStorageTierVarianceStatus.IN_REVIEW:
                        return True
                return False
            case ManualStorageTierVarianceStatus.IN_REVIEW:
                match next_:
                    case ManualStorageTierVarianceStatus.ARCHIVED:
                        return True
                return False
            case ManualStorageTierVarianceStatus.RESOLVED:
                return next_ == ManualStorageTierVarianceStatus.REOPENED or next_ == ManualStorageTierVarianceStatus.ARCHIVED
            case ManualStorageTierVarianceStatus.REOPENED:
                match next_:
                    case ManualStorageTierVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualStorageTierVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual storage tier variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual storage tier variance'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.cost - float(self.priority), 2)

    def copy(self) -> ManualStorageTierVariance:
        return ManualStorageTierVariance(
            code=self.code,
            name=self.name,
            discount=self.discount,
            tags=self.tags,
            channel=self.channel,
            priority=self.priority,
            notes=self.notes,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_storage_tier_variance(code: str, name: str) -> ManualStorageTierVariance:
    """Starts a manual storage tier variance in status open."""
    return ManualStorageTierVariance(
        code=code,
        name=name,
        discount=0.0,
        tags=[],
        channel="",
        priority=0,
        notes="",
        cost=0.0,
        status=ManualStorageTierVarianceStatus.OPEN,
    )


class ManualStorageTierVarianceRule(Protocol):
    """A rule a manual storage tier variance must pass. Check returns its problems, or none."""

    def check(self, item: ManualStorageTierVariance) -> list[str]: ...


@dataclass
class ManualStorageTierVarianceRequiredChannelRule:
    message: str

    def check(self, item: ManualStorageTierVariance) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStorageTierVarianceRequiredCodeRule:
    message: str

    def check(self, item: ManualStorageTierVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStorageTierVarianceNotesLengthRule:
    max_length: int

    def check(self, item: ManualStorageTierVariance) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualStorageTierVarianceCodeLengthRule:
    max_length: int

    def check(self, item: ManualStorageTierVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualStorageTierVarianceValidator:
    """Runs every rule of a manual storage tier variance."""

    rules: list[ManualStorageTierVarianceRule]

    def validate(self, item: ManualStorageTierVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualStorageTierVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualStorageTierVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_storage_tier_variance_validator() -> ManualStorageTierVarianceValidator:
    return ManualStorageTierVarianceValidator(
        rules=[ManualStorageTierVarianceRequiredChannelRule(message="manual storage tier variance needs a value"), ManualStorageTierVarianceRequiredCodeRule(message="manual storage tier variance needs a value"), ManualStorageTierVarianceNotesLengthRule(max_length=16), ManualStorageTierVarianceCodeLengthRule(max_length=32)],
    )


class ManualStorageTierVarianceStore(Protocol):
    """Keeps manual storage tier variances by code."""

    def find(self, code: str) -> ManualStorageTierVariance | None: ...

    def save(self, item: ManualStorageTierVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualStorageTierVariance]: ...


@dataclass
class MemoryManualStorageTierVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualStorageTierVariance]
    order: list[str]

    def find(self, code: str) -> ManualStorageTierVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualStorageTierVariance) -> None:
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

    def list(self) -> list[ManualStorageTierVariance]:
        out: list[ManualStorageTierVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_storage_tier_variance_store() -> ManualStorageTierVarianceStore:
    return MemoryManualStorageTierVarianceStore(items={}, order=[])


@dataclass
class CachedManualStorageTierVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualStorageTierVarianceStore
    entries: dict[str, ManualStorageTierVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualStorageTierVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualStorageTierVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualStorageTierVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualStorageTierVariance]:
        return self.inner.list()


def new_cached_manual_storage_tier_variance_store(
    inner: MemoryManualStorageTierVarianceStore,
    ttl: int,
    clock: Clock,
) -> ManualStorageTierVarianceStore:
    return CachedManualStorageTierVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualStorageTierVarianceQuery:
    """Selects manual storage tier variances. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualStorageTierVariance) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualStorageTierVariance]) -> list[ManualStorageTierVariance]:
        matched: list[ManualStorageTierVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_storage_tier_variances(
    store: ManualStorageTierVarianceStore,
    query: ManualStorageTierVarianceQuery,
) -> list[ManualStorageTierVariance]:
    return query.apply(store.list())


class ManualStorageTierVarianceModifier(Protocol):
    """One step of the manual storage tier variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualStorageTierVariance, value: float) -> float: ...


@dataclass
class MinimumManualStorageTierVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualStorageTierVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualStorageTierVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualStorageTierVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualStorageTierVariancePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ManualStorageTierVariance, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredManualStorageTierVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualStorageTierVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualStorageTierVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualStorageTierVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualStorageTierVarianceEngine:
    """Runs the manual storage tier variance steps in order and keeps a trace of each."""

    steps: list[ManualStorageTierVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualStorageTierVariance) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualStorageTierVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_storage_tier_variance_engine(flags: Registry) -> ManualStorageTierVarianceEngine:
    return ManualStorageTierVarianceEngine(
        steps=[MinimumManualStorageTierVarianceAdjuster(minimum=11.8), FlaggedManualStorageTierVarianceAdjuster(flags=flags, flag="manual-storage-tier-variance-batched", percent=-8.4), ManualStorageTierVariancePriorityOffsetAdjuster(weight=0.48), TieredManualStorageTierVarianceAdjuster(bounds=[3392.0, 5588.0], rates=[1.2, 0.97]), RoundingManualStorageTierVarianceAdjuster(step=0.25)],
        trace=[],
        floor=4.2,
        ceiling=98990.0,
    )


@dataclass
class ManualStorageTierVarianceReport:
    """Totals of manual storage tier variances by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_manual_storage_tier_variance_report(
    title: str,
    items: list[ManualStorageTierVariance],
    clock: Clock,
) -> ManualStorageTierVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualStorageTierVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualStorageTierVarianceManager:
    """Moves manual storage tier variances through their life cycle and keeps a journal of what it did."""

    store: ManualStorageTierVarianceStore
    validator: ManualStorageTierVarianceValidator
    clock: Clock
    journal: list[str]
    engine: ManualStorageTierVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual storage tier variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualStorageTierVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual storage tier variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualStorageTierVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual storage tier variance {code} not found")
        result = self.engine.price(item)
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


def new_manual_storage_tier_variance_manager(
    store: ManualStorageTierVarianceStore,
    clock: Clock,
    flags: Registry,
) -> ManualStorageTierVarianceManager:
    return ManualStorageTierVarianceManager(
        store=store,
        validator=default_manual_storage_tier_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_storage_tier_variance_engine(flags),
    )


def manual_storage_tier_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_manual_storage_tier_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_storage_tier_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_manual_storage_tier_variance(score: float) -> str:
    """Names the band a manual storage tier variance score falls in."""
    if score < 28.2:
        return "high"
    if score < 68.6:
        return "elevated"
    if score < 77.3:
        return "low"
    if score < 78.4:
        return "medium"
    return "ok"


def summarize_scheduled_query_cost_estimates_for_variance(
    items: list[ScheduledQueryCostEstimate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_manual_storage_tier_variances_from_estimate(
    items: list[ScheduledQueryCostEstimate],
) -> list[ManualStorageTierVariance]:
    out: list[ManualStorageTierVariance] = []
    for item in items:
        derived = new_manual_storage_tier_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_manual_storage_tier_variance(item: ManualStorageTierVariance) -> str:
    return normalize_query_cost_snapshot_code(item.code)


def summarize_seasonal_storage_tier_reviews_for_variance(
    items: list[SeasonalStorageTierReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_manual_storage_tier_variances_from_review(
    items: list[SeasonalStorageTierReview],
) -> list[ManualStorageTierVariance]:
    out: list[ManualStorageTierVariance] = []
    for item in items:
        derived = new_manual_storage_tier_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_manual_storage_tier_variance_extra(item: ManualStorageTierVariance) -> float:
    return capped_storage_tier_manifest_weight(1, True)
