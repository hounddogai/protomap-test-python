"""Dimension tiers: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionTierStatus(StrEnum):
    """Where a dimension tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DimensionTier:
    """The record of a dimension tier and its current status."""

    code: str
    title: str
    tags: list[str]
    ratio: float
    null_ratio: float
    currency: str
    status: DimensionTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionTierStatus) -> bool:
        match self.status:
            case DimensionTierStatus.CREATED:
                match next_:
                    case DimensionTierStatus.PUBLISHED | DimensionTierStatus.RETIRED:
                        return True
                return False
            case DimensionTierStatus.VALIDATED:
                return next_ == DimensionTierStatus.PUBLISHED or next_ == DimensionTierStatus.RETIRED
            case DimensionTierStatus.PUBLISHED:
                match next_:
                    case DimensionTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dimension tier'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.null_ratio - self.ratio, 2)

    def copy(self) -> DimensionTier:
        return DimensionTier(
            code=self.code,
            title=self.title,
            tags=self.tags,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dimension_tier(code: str, title: str) -> DimensionTier:
    """Starts a dimension tier in status created."""
    return DimensionTier(
        code=code,
        title=title,
        tags=[],
        ratio=0.0,
        null_ratio=0.0,
        currency="",
        status=DimensionTierStatus.CREATED,
    )


class DimensionTierRule(Protocol):
    """A rule a dimension tier must pass. Check returns its problems, or none."""

    def check(self, item: DimensionTier) -> list[str]: ...


@dataclass
class DimensionTierRequiredCodeRule:
    message: str

    def check(self, item: DimensionTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionTierRequiredTitleRule:
    message: str

    def check(self, item: DimensionTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionTierRequiredCurrencyRule:
    message: str

    def check(self, item: DimensionTier) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionTierCodePrefixRule:
    prefix: str

    def check(self, item: DimensionTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionTierValidator:
    """Runs every rule of a dimension tier."""

    rules: list[DimensionTierRule]

    def validate(self, item: DimensionTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_tier_validator() -> DimensionTierValidator:
    return DimensionTierValidator(
        rules=[DimensionTierRequiredCodeRule(message="dimension tier needs an entry"), DimensionTierRequiredTitleRule(message="dimension tier needs an entry"), DimensionTierRequiredCurrencyRule(message="dimension tier needs an entry"), DimensionTierCodePrefixRule(prefix="OPS")],
    )


class DimensionTierStore(Protocol):
    """Keeps dimension tiers by code."""

    def find(self, code: str) -> DimensionTier | None: ...

    def save(self, item: DimensionTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionTier]: ...


@dataclass
class MemoryDimensionTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionTier]
    order: list[str]

    def find(self, code: str) -> DimensionTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionTier) -> None:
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

    def list(self) -> list[DimensionTier]:
        out: list[DimensionTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_tier_store() -> DimensionTierStore:
    return MemoryDimensionTierStore(items={}, order=[])


@dataclass
class CachedDimensionTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionTierStore
    entries: dict[str, DimensionTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionTier]:
        return self.inner.list()


def new_cached_dimension_tier_store(inner: MemoryDimensionTierStore, ttl: int, clock: Clock) -> DimensionTierStore:
    return CachedDimensionTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionTierQuery:
    """Selects dimension tiers. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionTier]) -> list[DimensionTier]:
        matched: list[DimensionTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_tiers(store: DimensionTierStore, query: DimensionTierQuery) -> list[DimensionTier]:
    return query.apply(store.list())


class DimensionTierFactor(Protocol):
    """One step of the dimension tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionTier, value: float) -> float: ...


@dataclass
class TitleDimensionTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DimensionTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDimensionTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDimensionTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionTierRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: DimensionTier, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class FlaggedDimensionTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionTierEngine:
    """Runs the dimension tier steps in order and keeps a trace of each."""

    steps: list[DimensionTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionTier) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_tier_engine(flags: Registry) -> DimensionTierEngine:
    return DimensionTierEngine(
        steps=[TitleDimensionTierAdjuster(factors={"east": 1.19, "central": 0.79, "online": 0.91}), TieredDimensionTierAdjuster(bounds=[5582.0, 7273.0], rates=[0.93, 0.86]), MinimumDimensionTierAdjuster(minimum=0.7), DimensionTierRatioOffsetAdjuster(weight=1.96), FlaggedDimensionTierAdjuster(flags=flags, flag="dimension-tier-default", percent=-5.1)],
        trace=[],
        floor=1.6,
        ceiling=13278.9,
    )


@dataclass
class DimensionTierReport:
    """Totals of dimension tiers by title."""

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


def build_dimension_tier_report(title: str, items: list[DimensionTier], clock: Clock) -> DimensionTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DimensionTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_dimension_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def dimension_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_dimension_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
