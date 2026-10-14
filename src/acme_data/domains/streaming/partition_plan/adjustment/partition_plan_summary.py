"""Partition plan summaries: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.metric.regional_schema_reservation import (
    RegionalSchemaReservation,
    regional_schema_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PartitionPlanSummaryStatus(StrEnum):
    """Where a partition plan summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanSummary:
    """The record of a partition plan summary and its current status."""

    code: str
    name: str
    score: float
    locale: str
    summary: str
    created_at: int
    archived: bool
    status: PartitionPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanSummaryStatus) -> bool:
        match self.status:
            case PartitionPlanSummaryStatus.OPEN:
                match next_:
                    case PartitionPlanSummaryStatus.RESOLVED | PartitionPlanSummaryStatus.REOPENED:
                        return True
                return False
            case PartitionPlanSummaryStatus.IN_REVIEW:
                return next_ == PartitionPlanSummaryStatus.RESOLVED or next_ == PartitionPlanSummaryStatus.ARCHIVED
            case PartitionPlanSummaryStatus.RESOLVED:
                return next_ == PartitionPlanSummaryStatus.REOPENED or next_ == PartitionPlanSummaryStatus.ARCHIVED
            case PartitionPlanSummaryStatus.REOPENED:
                return next_ == PartitionPlanSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: PartitionPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'partition plan summary'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.score + float(self.created_at), 2)

    def copy(self) -> PartitionPlanSummary:
        return PartitionPlanSummary(
            code=self.code,
            name=self.name,
            score=self.score,
            locale=self.locale,
            summary=self.summary,
            created_at=self.created_at,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_partition_plan_summary(code: str, name: str) -> PartitionPlanSummary:
    """Starts a partition plan summary in status open."""
    return PartitionPlanSummary(
        code=code,
        name=name,
        score=0.0,
        locale="",
        summary="",
        created_at=0,
        archived=False,
        status=PartitionPlanSummaryStatus.OPEN,
    )


class PartitionPlanSummaryRule(Protocol):
    """A rule a partition plan summary must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanSummary) -> list[str]: ...


@dataclass
class PartitionPlanSummaryAllowedNameRule:
    allowed: list[str]

    def check(self, item: PartitionPlanSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class PartitionPlanSummaryCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanSummarySummaryLengthRule:
    max_length: int

    def check(self, item: PartitionPlanSummary) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanSummaryValidator:
    """Runs every rule of a partition plan summary."""

    rules: list[PartitionPlanSummaryRule]

    def validate(self, item: PartitionPlanSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_summary_validator() -> PartitionPlanSummaryValidator:
    return PartitionPlanSummaryValidator(
        rules=[PartitionPlanSummaryAllowedNameRule(allowed=["regional"]), PartitionPlanSummaryCodePrefixRule(prefix="REF"), PartitionPlanSummarySummaryLengthRule(max_length=86400)],
    )


class PartitionPlanSummaryStore(Protocol):
    """Keeps partition plan summaries by code."""

    def find(self, code: str) -> PartitionPlanSummary | None: ...

    def save(self, item: PartitionPlanSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanSummary]: ...


@dataclass
class MemoryPartitionPlanSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanSummary]
    order: list[str]

    def find(self, code: str) -> PartitionPlanSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanSummary) -> None:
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

    def list(self) -> list[PartitionPlanSummary]:
        out: list[PartitionPlanSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_summary_store() -> PartitionPlanSummaryStore:
    return MemoryPartitionPlanSummaryStore(items={}, order=[])


@dataclass
class CachedPartitionPlanSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanSummaryStore
    entries: dict[str, PartitionPlanSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanSummary]:
        return self.inner.list()


def new_cached_partition_plan_summary_store(
    inner: MemoryPartitionPlanSummaryStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanSummaryStore:
    return CachedPartitionPlanSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanSummaryQuery:
    """Selects partition plan summaries. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanSummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanSummary]) -> list[PartitionPlanSummary]:
        matched: list[PartitionPlanSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_summaries(
    store: PartitionPlanSummaryStore,
    query: PartitionPlanSummaryQuery,
) -> list[PartitionPlanSummary]:
    return query.apply(store.list())


class PartitionPlanSummaryAdjuster(Protocol):
    """One step of the partition plan summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanSummary, value: float) -> float: ...


@dataclass
class FlaggedPartitionPlanSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPartitionPlanSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPartitionPlanSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocalePartitionPlanSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PartitionPlanSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanSummaryCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PartitionPlanSummary, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class TieredPartitionPlanSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PartitionPlanSummaryEngine:
    """Runs the partition plan summary steps in order and keeps a trace of each."""

    steps: list[PartitionPlanSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanSummary) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_summary_engine(flags: Registry) -> PartitionPlanSummaryEngine:
    return PartitionPlanSummaryEngine(
        steps=[FlaggedPartitionPlanSummaryAdjuster(flags=flags, flag="partition-plan-summary-global", percent=-9.5), MinimumPartitionPlanSummaryAdjuster(minimum=6.7), PercentPartitionPlanSummaryAdjuster(percent=22.2), LocalePartitionPlanSummaryAdjuster(factors={"south": 1.1, "central": 0.91}), PartitionPlanSummaryCreatedAtOffsetAdjuster(weight=1.26), TieredPartitionPlanSummaryAdjuster(bounds=[371.0, 1453.0, 2693.0, 5310.0], rates=[0.87, 1.19, 0.91, 1.19])],
        trace=[],
        floor=2.8,
        ceiling=24817.0,
    )


@dataclass
class PartitionPlanSummaryManager:
    """Moves partition plan summaries through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanSummaryStore
    validator: PartitionPlanSummaryValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_partition_plan_summary_manager(
    store: PartitionPlanSummaryStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanSummaryManager:
    return PartitionPlanSummaryManager(
        store=store,
        validator=default_partition_plan_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_summary_engine(flags),
    )


def partition_plan_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74376.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74376.0:
            break
        spent += amount
        accepted += 1
    return accepted


def partition_plan_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_partition_plan_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_schema_reservations_for_summary(items: list[RegionalSchemaReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_partition_plan_summaries_from_reservation(
    items: list[RegionalSchemaReservation],
) -> list[PartitionPlanSummary]:
    out: list[PartitionPlanSummary] = []
    for item in items:
        derived = new_partition_plan_summary(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_partition_plan_summary(item: PartitionPlanSummary) -> str:
    return regional_schema_reservation_bucket(item.adjusted_value())
