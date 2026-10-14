"""Fallback partition plan variances: the record, its validation rules, stores, calculation, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_entry.lenient_partition_plan_quota import (
    classify_lenient_partition_plan_quota,
)
from acme_data.domains.streaming.partition_plan.plan_entry.partition_plan_baseline import PartitionPlanBaseline
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackPartitionPlanVarianceStatus(StrEnum):
    """Where a fallback partition plan variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackPartitionPlanVariance:
    """The record of a fallback partition plan variance and its current status."""

    code: str
    name: str
    timezone: str
    grace_days: int
    tags: list[str]
    watermark: int
    drift: float
    null_ratio: float
    version: int
    status: FallbackPartitionPlanVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackPartitionPlanVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackPartitionPlanVarianceStatus) -> bool:
        match self.status:
            case FallbackPartitionPlanVarianceStatus.DRAFT:
                return next_ == FallbackPartitionPlanVarianceStatus.CLOSED
            case FallbackPartitionPlanVarianceStatus.PENDING:
                return next_ == FallbackPartitionPlanVarianceStatus.CLOSED
            case FallbackPartitionPlanVarianceStatus.ACTIVE:
                match next_:
                    case FallbackPartitionPlanVarianceStatus.CLOSED:
                        return True
                return False
            case FallbackPartitionPlanVarianceStatus.SUSPENDED:
                return next_ == FallbackPartitionPlanVarianceStatus.CLOSED
        return False

    def move_to(self, next_: FallbackPartitionPlanVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback partition plan variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(self.null_ratio - float(self.grace_days), 2)

    def copy(self) -> FallbackPartitionPlanVariance:
        return FallbackPartitionPlanVariance(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            grace_days=self.grace_days,
            tags=self.tags,
            watermark=self.watermark,
            drift=self.drift,
            null_ratio=self.null_ratio,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_partition_plan_variance(code: str, name: str) -> FallbackPartitionPlanVariance:
    """Starts a fallback partition plan variance in status draft."""
    return FallbackPartitionPlanVariance(
        code=code,
        name=name,
        timezone="",
        grace_days=0,
        tags=[],
        watermark=0,
        drift=0.0,
        null_ratio=0.0,
        version=0,
        status=FallbackPartitionPlanVarianceStatus.DRAFT,
    )


class FallbackPartitionPlanVarianceRule(Protocol):
    """A rule a fallback partition plan variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackPartitionPlanVariance) -> list[str]: ...


@dataclass
class FallbackPartitionPlanVarianceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackPartitionPlanVariance) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackPartitionPlanVarianceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackPartitionPlanVariance) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackPartitionPlanVarianceNameLengthRule:
    max_length: int

    def check(self, item: FallbackPartitionPlanVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackPartitionPlanVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackPartitionPlanVariance) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackPartitionPlanVarianceValidator:
    """Runs every rule of a fallback partition plan variance."""

    rules: list[FallbackPartitionPlanVarianceRule]

    def validate(self, item: FallbackPartitionPlanVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackPartitionPlanVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackPartitionPlanVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_partition_plan_variance_validator() -> FallbackPartitionPlanVarianceValidator:
    return FallbackPartitionPlanVarianceValidator(
        rules=[FallbackPartitionPlanVarianceTagsLimitRule(max_count=64, banned=["manual", "capped"]), FallbackPartitionPlanVarianceNullRatioRangeRule(min=4.9, max=4121.9), FallbackPartitionPlanVarianceNameLengthRule(max_length=86400), FallbackPartitionPlanVarianceDriftRangeRule(min=1.0, max=4466.9)],
    )


class FallbackPartitionPlanVarianceStore(Protocol):
    """Keeps fallback partition plan variances by code."""

    def find(self, code: str) -> FallbackPartitionPlanVariance | None: ...

    def save(self, item: FallbackPartitionPlanVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackPartitionPlanVariance]: ...


@dataclass
class MemoryFallbackPartitionPlanVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackPartitionPlanVariance]
    order: list[str]

    def find(self, code: str) -> FallbackPartitionPlanVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackPartitionPlanVariance) -> None:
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

    def list(self) -> list[FallbackPartitionPlanVariance]:
        out: list[FallbackPartitionPlanVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_partition_plan_variance_store() -> FallbackPartitionPlanVarianceStore:
    return MemoryFallbackPartitionPlanVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackPartitionPlanVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackPartitionPlanVarianceStore
    entries: dict[str, FallbackPartitionPlanVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackPartitionPlanVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackPartitionPlanVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackPartitionPlanVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackPartitionPlanVariance]:
        return self.inner.list()


def new_cached_fallback_partition_plan_variance_store(
    inner: MemoryFallbackPartitionPlanVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackPartitionPlanVarianceStore:
    return CachedFallbackPartitionPlanVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackPartitionPlanVarianceQuery:
    """Selects fallback partition plan variances. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackPartitionPlanVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackPartitionPlanVariance]) -> list[FallbackPartitionPlanVariance]:
        matched: list[FallbackPartitionPlanVariance] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_partition_plan_variances(
    store: FallbackPartitionPlanVarianceStore,
    query: FallbackPartitionPlanVarianceQuery,
) -> list[FallbackPartitionPlanVariance]:
    return query.apply(store.list())


class FallbackPartitionPlanVarianceModifier(Protocol):
    """One step of the fallback partition plan variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackPartitionPlanVariance, value: float) -> float: ...


@dataclass
class FallbackPartitionPlanVarianceDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: FallbackPartitionPlanVariance, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredFallbackPartitionPlanVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackPartitionPlanVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackPartitionPlanVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackPartitionPlanVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackPartitionPlanVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackPartitionPlanVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackPartitionPlanVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackPartitionPlanVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackPartitionPlanVarianceEngine:
    """Runs the fallback partition plan variance steps in order and keeps a trace of each."""

    steps: list[FallbackPartitionPlanVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackPartitionPlanVariance) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackPartitionPlanVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_partition_plan_variance_engine(flags: Registry) -> FallbackPartitionPlanVarianceEngine:
    return FallbackPartitionPlanVarianceEngine(
        steps=[FallbackPartitionPlanVarianceDriftOffsetAdjuster(weight=1.46), TieredFallbackPartitionPlanVarianceAdjuster(bounds=[2217.0, 2915.0, 8832.0], rates=[0.88, 0.93, 0.95]), FlaggedFallbackPartitionPlanVarianceAdjuster(flags=flags, flag="fallback-partition-plan-variance-rolling", percent=9.2), RoundingFallbackPartitionPlanVarianceAdjuster(step=0.5), MinimumFallbackPartitionPlanVarianceAdjuster(minimum=46.6)],
        trace=[],
        floor=2.8,
        ceiling=81065.2,
    )


@dataclass
class FallbackPartitionPlanVarianceReport:
    """Totals of fallback partition plan variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_partition_plan_variance_report(
    title: str,
    items: list[FallbackPartitionPlanVariance],
    clock: Clock,
) -> FallbackPartitionPlanVarianceReport:
    groups: dict[str, list[FallbackPartitionPlanVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackPartitionPlanVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return FallbackPartitionPlanVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackPartitionPlanVarianceService:
    """Moves fallback partition plan variances through their life cycle and keeps a journal of what it did."""

    store: FallbackPartitionPlanVarianceStore
    validator: FallbackPartitionPlanVarianceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackPartitionPlanVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback partition plan variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackPartitionPlanVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback partition plan variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackPartitionPlanVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback partition plan variance {code} not found")
        result = self.engine.price(item)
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


def new_fallback_partition_plan_variance_service(
    store: FallbackPartitionPlanVarianceStore,
    clock: Clock,
    flags: Registry,
) -> FallbackPartitionPlanVarianceService:
    return FallbackPartitionPlanVarianceService(
        store=store,
        validator=default_fallback_partition_plan_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_partition_plan_variance_engine(flags),
    )


def fallback_partition_plan_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_partition_plan_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def fallback_partition_plan_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81811.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81811.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_partition_plan_baselines_for_variance(items: list[PartitionPlanBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_fallback_partition_plan_variances_from_baseline(
    items: list[PartitionPlanBaseline],
) -> list[FallbackPartitionPlanVariance]:
    out: list[FallbackPartitionPlanVariance] = []
    for item in items:
        derived = new_fallback_partition_plan_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_fallback_partition_plan_variance(item: FallbackPartitionPlanVariance) -> str:
    return classify_lenient_partition_plan_quota(item.net_volume())
