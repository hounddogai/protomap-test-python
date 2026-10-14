"""Lenient schema milestones: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.metric.global_consumer_lag_notice import GlobalConsumerLagNotice
from acme_data.domains.streaming.consumer_lag.metric.strict_consumer_lag_entry import (
    classify_strict_consumer_lag_entry,
)
from acme_data.domains.streaming.replay.replay_summary.capped_replay_threshold import capped_replay_threshold_bucket
from acme_data.domains.streaming.replay.replay_summary.lenient_replay_preference import LenientReplayPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientSchemaMilestoneStatus(StrEnum):
    """Where a lenient schema milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientSchemaMilestone:
    """One lenient schema milestone, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    watermark: int
    batch_size: int
    region: str
    dataset_id: str
    margin: float
    status: LenientSchemaMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaMilestoneStatus) -> bool:
        match self.status:
            case LenientSchemaMilestoneStatus.PROPOSED:
                return next_ == LenientSchemaMilestoneStatus.APPROVED or next_ == LenientSchemaMilestoneStatus.REJECTED
            case LenientSchemaMilestoneStatus.APPROVED:
                return next_ == LenientSchemaMilestoneStatus.WITHDRAWN
            case LenientSchemaMilestoneStatus.REJECTED:
                return next_ == LenientSchemaMilestoneStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientSchemaMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient schema milestone'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.watermark) * float(self.batch_size), 2)

    def copy(self) -> LenientSchemaMilestone:
        return LenientSchemaMilestone(
            code=self.code,
            name=self.name,
            limit=self.limit,
            watermark=self.watermark,
            batch_size=self.batch_size,
            region=self.region,
            dataset_id=self.dataset_id,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_schema_milestone(code: str, name: str) -> LenientSchemaMilestone:
    """Starts a lenient schema milestone in status proposed."""
    return LenientSchemaMilestone(
        code=code,
        name=name,
        limit=0,
        watermark=0,
        batch_size=0,
        region="",
        dataset_id="",
        margin=0.0,
        status=LenientSchemaMilestoneStatus.PROPOSED,
    )


class LenientSchemaMilestoneRule(Protocol):
    """A rule a lenient schema milestone must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaMilestone) -> list[str]: ...


@dataclass
class LenientSchemaMilestoneNameLengthRule:
    max_length: int

    def check(self, item: LenientSchemaMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaMilestoneAllowedRegionRule:
    allowed: list[str]

    def check(self, item: LenientSchemaMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is inconsistent"]
        return []


@dataclass
class LenientSchemaMilestoneMarginRangeRule:
    min: float
    max: float

    def check(self, item: LenientSchemaMilestone) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSchemaMilestoneRegionLengthRule:
    max_length: int

    def check(self, item: LenientSchemaMilestone) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: LenientSchemaMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientSchemaMilestoneDatasetIdLengthRule:
    max_length: int

    def check(self, item: LenientSchemaMilestone) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaMilestoneValidator:
    """Runs every rule of a lenient schema milestone."""

    rules: list[LenientSchemaMilestoneRule]

    def validate(self, item: LenientSchemaMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientSchemaMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_milestone_validator() -> LenientSchemaMilestoneValidator:
    return LenientSchemaMilestoneValidator(
        rules=[LenientSchemaMilestoneNameLengthRule(max_length=3600), LenientSchemaMilestoneAllowedRegionRule(allowed=["seasonal"]), LenientSchemaMilestoneMarginRangeRule(min=9.9, max=1215.8), LenientSchemaMilestoneRegionLengthRule(max_length=64), LenientSchemaMilestoneCodePrefixRule(prefix="ACM"), LenientSchemaMilestoneDatasetIdLengthRule(max_length=86400)],
    )


class LenientSchemaMilestoneStore(Protocol):
    """Keeps lenient schema milestones by code."""

    def find(self, code: str) -> LenientSchemaMilestone | None: ...

    def save(self, item: LenientSchemaMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSchemaMilestone]: ...


@dataclass
class MemoryLenientSchemaMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSchemaMilestone]
    order: list[str]

    def find(self, code: str) -> LenientSchemaMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSchemaMilestone) -> None:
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

    def list(self) -> list[LenientSchemaMilestone]:
        out: list[LenientSchemaMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schema_milestone_store() -> LenientSchemaMilestoneStore:
    return MemoryLenientSchemaMilestoneStore(items={}, order=[])


@dataclass
class CachedLenientSchemaMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSchemaMilestoneStore
    entries: dict[str, LenientSchemaMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSchemaMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSchemaMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSchemaMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSchemaMilestone]:
        return self.inner.list()


def new_cached_lenient_schema_milestone_store(
    inner: MemoryLenientSchemaMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LenientSchemaMilestoneStore:
    return CachedLenientSchemaMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSchemaMilestoneQuery:
    """Selects lenient schema milestones. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSchemaMilestone) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSchemaMilestone]) -> list[LenientSchemaMilestone]:
        matched: list[LenientSchemaMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schema_milestones(
    store: LenientSchemaMilestoneStore,
    query: LenientSchemaMilestoneQuery,
) -> list[LenientSchemaMilestone]:
    return query.apply(store.list())


class LenientSchemaMilestoneStep(Protocol):
    """One step of the lenient schema milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float: ...


@dataclass
class MinimumLenientSchemaMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionLenientSchemaMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientSchemaMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientSchemaMilestoneBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TieredLenientSchemaMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientSchemaMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientSchemaMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientSchemaMilestoneEngine:
    """Runs the lenient schema milestone steps in order and keeps a trace of each."""

    steps: list[LenientSchemaMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientSchemaMilestone) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[LenientSchemaMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_schema_milestone_engine() -> LenientSchemaMilestoneEngine:
    return LenientSchemaMilestoneEngine(
        steps=[MinimumLenientSchemaMilestoneAdjuster(minimum=47.9), RegionLenientSchemaMilestoneAdjuster(factors={"retail": 1.03, "west": 0.78}), PercentLenientSchemaMilestoneAdjuster(percent=5.7), LenientSchemaMilestoneBatchSizeOffsetAdjuster(weight=0.13), TieredLenientSchemaMilestoneAdjuster(bounds=[1659.0, 6174.0, 6895.0], rates=[0.9, 1.1, 0.87]), CapLenientSchemaMilestoneAdjuster(cap=37604.0)],
        trace=[],
        floor=1.0,
        ceiling=68885.3,
    )


@dataclass
class LenientSchemaMilestoneReport:
    """Totals of lenient schema milestones by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_lenient_schema_milestone_report(
    title: str,
    items: list[LenientSchemaMilestone],
    clock: Clock,
) -> LenientSchemaMilestoneReport:
    groups: dict[str, list[LenientSchemaMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientSchemaMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LenientSchemaMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_schema_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86600.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86600.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_schema_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_lenient_schema_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_consumer_lag_notices_for_milestone(items: list[GlobalConsumerLagNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_lenient_schema_milestones_from_notice(
    items: list[GlobalConsumerLagNotice],
) -> list[LenientSchemaMilestone]:
    out: list[LenientSchemaMilestone] = []
    for item in items:
        derived = new_lenient_schema_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_lenient_schema_milestone(item: LenientSchemaMilestone) -> str:
    return classify_strict_consumer_lag_entry(item.projected_value())


def summarize_lenient_replay_preferences_for_milestone(items: list[LenientReplayPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_schema_milestones_from_preference(
    items: list[LenientReplayPreference],
) -> list[LenientSchemaMilestone]:
    out: list[LenientSchemaMilestone] = []
    for item in items:
        derived = new_lenient_schema_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_lenient_schema_milestone_extra(item: LenientSchemaMilestone) -> str:
    return capped_replay_threshold_bucket(item.projected_value())
