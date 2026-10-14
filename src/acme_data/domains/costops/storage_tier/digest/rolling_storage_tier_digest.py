"""Rolling storage tier digests: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.tier_adjustment.lenient_storage_tier_adjustment import (
    LenientStorageTierAdjustment,
    classify_lenient_storage_tier_adjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingStorageTierDigestStatus(StrEnum):
    """Where a rolling storage tier digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingStorageTierDigest:
    """The record of a rolling storage tier digest and its current status."""

    code: str
    label: str
    notes: str
    cost: float
    freshness_hours: int
    approved: bool
    partition: str
    minimum: float
    drift: float
    status: RollingStorageTierDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStorageTierDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingStorageTierDigestStatus) -> bool:
        match self.status:
            case RollingStorageTierDigestStatus.NEW:
                return next_ == RollingStorageTierDigestStatus.DONE
            case RollingStorageTierDigestStatus.QUEUED:
                match next_:
                    case RollingStorageTierDigestStatus.DONE | RollingStorageTierDigestStatus.FAILED:
                        return True
                return False
            case RollingStorageTierDigestStatus.RUNNING:
                match next_:
                    case RollingStorageTierDigestStatus.DONE | RollingStorageTierDigestStatus.FAILED:
                        return True
                return False
            case RollingStorageTierDigestStatus.DONE:
                match next_:
                    case RollingStorageTierDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingStorageTierDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling storage tier digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(self.drift + float(self.freshness_hours), 2)

    def copy(self) -> RollingStorageTierDigest:
        return RollingStorageTierDigest(
            code=self.code,
            label=self.label,
            notes=self.notes,
            cost=self.cost,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            partition=self.partition,
            minimum=self.minimum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_storage_tier_digest(code: str, label: str) -> RollingStorageTierDigest:
    """Starts a rolling storage tier digest in status new."""
    return RollingStorageTierDigest(
        code=code,
        label=label,
        notes="",
        cost=0.0,
        freshness_hours=0,
        approved=False,
        partition="",
        minimum=0.0,
        drift=0.0,
        status=RollingStorageTierDigestStatus.NEW,
    )


class RollingStorageTierDigestRule(Protocol):
    """A rule a rolling storage tier digest must pass. Check returns its problems, or none."""

    def check(self, item: RollingStorageTierDigest) -> list[str]: ...


@dataclass
class RollingStorageTierDigestCodeLengthRule:
    max_length: int

    def check(self, item: RollingStorageTierDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStorageTierDigestCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingStorageTierDigest) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStorageTierDigestFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RollingStorageTierDigest) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class RollingStorageTierDigestAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: RollingStorageTierDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is blocked"]
        return []


@dataclass
class RollingStorageTierDigestCodePrefixRule:
    prefix: str

    def check(self, item: RollingStorageTierDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingStorageTierDigestApprovedGuardRule:
    limit: float

    def check(self, item: RollingStorageTierDigest) -> list[str]:
        if item.approved and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while approved"]
        return []


@dataclass
class RollingStorageTierDigestValidator:
    """Runs every rule of a rolling storage tier digest."""

    rules: list[RollingStorageTierDigestRule]

    def validate(self, item: RollingStorageTierDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStorageTierDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStorageTierDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_storage_tier_digest_validator() -> RollingStorageTierDigestValidator:
    return RollingStorageTierDigestValidator(
        rules=[RollingStorageTierDigestCodeLengthRule(max_length=80), RollingStorageTierDigestCostRangeRule(min=4.9, max=4116.7), RollingStorageTierDigestFreshnessHoursRangeRule(min=32, max=80), RollingStorageTierDigestAllowedPartitionRule(allowed=["regional", "pending", "legacy"]), RollingStorageTierDigestCodePrefixRule(prefix="X"), RollingStorageTierDigestApprovedGuardRule(limit=6.3)],
    )


class RollingStorageTierDigestStore(Protocol):
    """Keeps rolling storage tier digests by code."""

    def find(self, code: str) -> RollingStorageTierDigest | None: ...

    def save(self, item: RollingStorageTierDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStorageTierDigest]: ...


@dataclass
class MemoryRollingStorageTierDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStorageTierDigest]
    order: list[str]

    def find(self, code: str) -> RollingStorageTierDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStorageTierDigest) -> None:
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

    def list(self) -> list[RollingStorageTierDigest]:
        out: list[RollingStorageTierDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_storage_tier_digest_store() -> RollingStorageTierDigestStore:
    return MemoryRollingStorageTierDigestStore(items={}, order=[])


@dataclass
class CachedRollingStorageTierDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStorageTierDigestStore
    entries: dict[str, RollingStorageTierDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStorageTierDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStorageTierDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStorageTierDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStorageTierDigest]:
        return self.inner.list()


def new_cached_rolling_storage_tier_digest_store(
    inner: MemoryRollingStorageTierDigestStore,
    ttl: int,
    clock: Clock,
) -> RollingStorageTierDigestStore:
    return CachedRollingStorageTierDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStorageTierDigestQuery:
    """Selects rolling storage tier digests. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStorageTierDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStorageTierDigest]) -> list[RollingStorageTierDigest]:
        matched: list[RollingStorageTierDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_storage_tier_digests(
    store: RollingStorageTierDigestStore,
    query: RollingStorageTierDigestQuery,
) -> list[RollingStorageTierDigest]:
    return query.apply(store.list())


class RollingStorageTierDigestStep(Protocol):
    """One step of the rolling storage tier digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStorageTierDigest, value: float) -> float: ...


@dataclass
class RollingStorageTierDigestMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: RollingStorageTierDigest, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredRollingStorageTierDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingStorageTierDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingStorageTierDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingStorageTierDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRollingStorageTierDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingStorageTierDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingStorageTierDigestEngine:
    """Runs the rolling storage tier digest steps in order and keeps a trace of each."""

    steps: list[RollingStorageTierDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingStorageTierDigest) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[RollingStorageTierDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_storage_tier_digest_engine() -> RollingStorageTierDigestEngine:
    return RollingStorageTierDigestEngine(
        steps=[RollingStorageTierDigestMinimumOffsetAdjuster(weight=0.2), TieredRollingStorageTierDigestAdjuster(bounds=[7481.0, 8508.0], rates=[1.12, 1.06]), RoundingRollingStorageTierDigestAdjuster(step=1.0), LabelRollingStorageTierDigestAdjuster(factors={"north": 0.91, "west": 1.39, "retail": 1.38})],
        trace=[],
        floor=3.0,
        ceiling=16226.5,
    )


@dataclass
class RollingStorageTierDigestReport:
    """Totals of rolling storage tier digests by label."""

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


def build_rolling_storage_tier_digest_report(
    title: str,
    items: list[RollingStorageTierDigest],
    clock: Clock,
) -> RollingStorageTierDigestReport:
    groups: dict[str, list[RollingStorageTierDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingStorageTierDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RollingStorageTierDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_storage_tier_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_storage_tier_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_lenient_storage_tier_adjustments_for_digest(
    items: list[LenientStorageTierAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rolling_storage_tier_digests_from_adjustment(
    items: list[LenientStorageTierAdjustment],
) -> list[RollingStorageTierDigest]:
    out: list[RollingStorageTierDigest] = []
    for item in items:
        derived = new_rolling_storage_tier_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_rolling_storage_tier_digest(item: RollingStorageTierDigest) -> str:
    return classify_lenient_storage_tier_adjustment(item.net_exposure())
