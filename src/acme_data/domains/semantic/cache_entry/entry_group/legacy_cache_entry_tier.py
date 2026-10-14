"""Legacy cache entry tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCacheEntryTierStatus(StrEnum):
    """Where a legacy cache entry tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyCacheEntryTier:
    """A legacy cache entry tier. Its code is unique within a tenant."""

    code: str
    title: str
    grace_days: int
    description: str
    ceiling: float
    cost: float
    threshold: float
    score: float
    partition: str
    contact_email: str
    budget: float
    status: LegacyCacheEntryTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCacheEntryTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyCacheEntryTierStatus) -> bool:
        match self.status:
            case LegacyCacheEntryTierStatus.NEW:
                match next_:
                    case LegacyCacheEntryTierStatus.RUNNING:
                        return True
                return False
            case LegacyCacheEntryTierStatus.QUEUED:
                match next_:
                    case LegacyCacheEntryTierStatus.DONE:
                        return True
                return False
            case LegacyCacheEntryTierStatus.RUNNING:
                return next_ == LegacyCacheEntryTierStatus.FAILED
            case LegacyCacheEntryTierStatus.DONE:
                match next_:
                    case LegacyCacheEntryTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCacheEntryTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cache entry tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) + self.cost, 2)

    def copy(self) -> LegacyCacheEntryTier:
        return LegacyCacheEntryTier(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            description=self.description,
            ceiling=self.ceiling,
            cost=self.cost,
            threshold=self.threshold,
            score=self.score,
            partition=self.partition,
            contact_email=self.contact_email,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_cache_entry_tier(code: str, title: str) -> LegacyCacheEntryTier:
    """Starts a legacy cache entry tier in status new."""
    return LegacyCacheEntryTier(
        code=code,
        title=title,
        grace_days=0,
        description="",
        ceiling=0.0,
        cost=0.0,
        threshold=0.0,
        score=0.0,
        partition="",
        contact_email="",
        budget=0.0,
        status=LegacyCacheEntryTierStatus.NEW,
    )


class LegacyCacheEntryTierRule(Protocol):
    """A rule a legacy cache entry tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCacheEntryTier) -> list[str]: ...


@dataclass
class LegacyCacheEntryTierTitleLengthRule:
    max_length: int

    def check(self, item: LegacyCacheEntryTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCacheEntryTierCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCacheEntryTier) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LegacyCacheEntryTierPartitionLengthRule:
    max_length: int

    def check(self, item: LegacyCacheEntryTier) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCacheEntryTierRequiredPartitionRule:
    message: str

    def check(self, item: LegacyCacheEntryTier) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCacheEntryTierGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCacheEntryTier) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCacheEntryTierCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCacheEntryTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCacheEntryTierValidator:
    """Runs every rule of a legacy cache entry tier."""

    rules: list[LegacyCacheEntryTierRule]

    def validate(self, item: LegacyCacheEntryTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCacheEntryTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCacheEntryTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cache_entry_tier_validator() -> LegacyCacheEntryTierValidator:
    return LegacyCacheEntryTierValidator(
        rules=[LegacyCacheEntryTierTitleLengthRule(max_length=1000), LegacyCacheEntryTierCostRangeRule(min=2.7, max=2485.1), LegacyCacheEntryTierPartitionLengthRule(max_length=255), LegacyCacheEntryTierRequiredPartitionRule(message="legacy cache entry tier needs an entry"), LegacyCacheEntryTierGraceDaysRangeRule(min=64, max=120), LegacyCacheEntryTierCodePrefixRule(prefix="X")],
    )


class LegacyCacheEntryTierStore(Protocol):
    """Keeps legacy cache entry tiers by code."""

    def find(self, code: str) -> LegacyCacheEntryTier | None: ...

    def save(self, item: LegacyCacheEntryTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCacheEntryTier]: ...


@dataclass
class MemoryLegacyCacheEntryTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCacheEntryTier]
    order: list[str]

    def find(self, code: str) -> LegacyCacheEntryTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCacheEntryTier) -> None:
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

    def list(self) -> list[LegacyCacheEntryTier]:
        out: list[LegacyCacheEntryTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cache_entry_tier_store() -> LegacyCacheEntryTierStore:
    return MemoryLegacyCacheEntryTierStore(items={}, order=[])


@dataclass
class CachedLegacyCacheEntryTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCacheEntryTierStore
    entries: dict[str, LegacyCacheEntryTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCacheEntryTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCacheEntryTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCacheEntryTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCacheEntryTier]:
        return self.inner.list()


def new_cached_legacy_cache_entry_tier_store(
    inner: MemoryLegacyCacheEntryTierStore,
    ttl: int,
    clock: Clock,
) -> LegacyCacheEntryTierStore:
    return CachedLegacyCacheEntryTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCacheEntryTierQuery:
    """Selects legacy cache entry tiers. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCacheEntryTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCacheEntryTier]) -> list[LegacyCacheEntryTier]:
        matched: list[LegacyCacheEntryTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cache_entry_tiers(
    store: LegacyCacheEntryTierStore,
    query: LegacyCacheEntryTierQuery,
) -> list[LegacyCacheEntryTier]:
    return query.apply(store.list())


class LegacyCacheEntryTierAdjuster(Protocol):
    """One step of the legacy cache entry tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCacheEntryTier, value: float) -> float: ...


@dataclass
class LegacyCacheEntryTierGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: LegacyCacheEntryTier, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapLegacyCacheEntryTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCacheEntryTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyCacheEntryTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCacheEntryTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyCacheEntryTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCacheEntryTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyCacheEntryTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCacheEntryTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyCacheEntryTierEngine:
    """Runs the legacy cache entry tier steps in order and keeps a trace of each."""

    steps: list[LegacyCacheEntryTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyCacheEntryTier) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCacheEntryTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_cache_entry_tier_engine() -> LegacyCacheEntryTierEngine:
    return LegacyCacheEntryTierEngine(
        steps=[LegacyCacheEntryTierGraceDaysOffsetAdjuster(weight=0.36), CapLegacyCacheEntryTierAdjuster(cap=28610.0), RoundingLegacyCacheEntryTierAdjuster(step=0.1), TieredLegacyCacheEntryTierAdjuster(bounds=[553.0, 1607.0, 3350.0], rates=[1.08, 1.03, 0.91]), MinimumLegacyCacheEntryTierAdjuster(minimum=42.1)],
        trace=[],
        floor=0.5,
        ceiling=31089.8,
    )


@dataclass
class LegacyCacheEntryTierView:
    """How screens and exports show a legacy cache entry tier."""

    code: str
    title_text: str
    grace_days: str
    description: str
    ceiling: str
    cost_text: str
    threshold: str
    score: str
    partition: str
    contact_email_text: str
    budget: str
    status_label: str


def to_legacy_cache_entry_tier_view(item: LegacyCacheEntryTier) -> LegacyCacheEntryTierView:
    return LegacyCacheEntryTierView(
        code=item.code,
        title_text=item.title,
        grace_days=str(item.grace_days),
        description=item.description,
        ceiling=format(item.ceiling, ".2f"),
        cost_text=format(item.cost, ".2f"),
        threshold=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        partition=truncate(item.partition, 64),
        contact_email_text=item.contact_email,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cache_entry_tier_views(items: list[LegacyCacheEntryTier]) -> list[LegacyCacheEntryTierView]:
    views: list[LegacyCacheEntryTierView] = []
    for item in items:
        views.append(to_legacy_cache_entry_tier_view(item))
    return views


def sum_legacy_cache_entry_tier_view(view: LegacyCacheEntryTierView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_ceiling = float(view.ceiling)
    parsed_cost = float(view.cost_text)
    return float(parsed_grace_days) + parsed_ceiling + parsed_cost


@dataclass
class LegacyCacheEntryTierReport:
    """Totals of legacy cache entry tiers by title."""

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


def build_legacy_cache_entry_tier_report(
    title: str,
    items: list[LegacyCacheEntryTier],
    clock: Clock,
) -> LegacyCacheEntryTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCacheEntryTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_cache_entry_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def legacy_cache_entry_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15577.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15577.0:
            break
        spent += amount
        accepted += 1
    return accepted
