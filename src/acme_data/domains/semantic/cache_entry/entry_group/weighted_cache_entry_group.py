"""Weighted cache entry groups: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCacheEntryGroupStatus(StrEnum):
    """Where a weighted cache entry group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedCacheEntryGroup:
    """One weighted cache entry group, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    visible: bool
    discount: float
    status: WeightedCacheEntryGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCacheEntryGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedCacheEntryGroupStatus) -> bool:
        match self.status:
            case WeightedCacheEntryGroupStatus.IDLE:
                match next_:
                    case WeightedCacheEntryGroupStatus.WARMING:
                        return True
                return False
            case WeightedCacheEntryGroupStatus.WARMING:
                return next_ == WeightedCacheEntryGroupStatus.READY
            case WeightedCacheEntryGroupStatus.READY:
                match next_:
                    case WeightedCacheEntryGroupStatus.STOPPED:
                        return True
                return False
            case WeightedCacheEntryGroupStatus.DRAINING:
                match next_:
                    case WeightedCacheEntryGroupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCacheEntryGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cache entry group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted cache entry group'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> WeightedCacheEntryGroup:
        return WeightedCacheEntryGroup(
            code=self.code,
            name=self.name,
            summary=self.summary,
            visible=self.visible,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_cache_entry_group(code: str, name: str) -> WeightedCacheEntryGroup:
    """Starts a weighted cache entry group in status idle."""
    return WeightedCacheEntryGroup(
        code=code,
        name=name,
        summary="",
        visible=False,
        discount=0.0,
        status=WeightedCacheEntryGroupStatus.IDLE,
    )


class WeightedCacheEntryGroupRule(Protocol):
    """A rule a weighted cache entry group must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCacheEntryGroup) -> list[str]: ...


@dataclass
class WeightedCacheEntryGroupCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCacheEntryGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCacheEntryGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedCacheEntryGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class WeightedCacheEntryGroupVisibleGuardRule:
    limit: float

    def check(self, item: WeightedCacheEntryGroup) -> list[str]:
        if item.visible and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while visible"]
        return []


@dataclass
class WeightedCacheEntryGroupRequiredSummaryRule:
    message: str

    def check(self, item: WeightedCacheEntryGroup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCacheEntryGroupSummaryLengthRule:
    max_length: int

    def check(self, item: WeightedCacheEntryGroup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCacheEntryGroupValidator:
    """Runs every rule of a weighted cache entry group."""

    rules: list[WeightedCacheEntryGroupRule]

    def validate(self, item: WeightedCacheEntryGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCacheEntryGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCacheEntryGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cache_entry_group_validator() -> WeightedCacheEntryGroupValidator:
    return WeightedCacheEntryGroupValidator(
        rules=[WeightedCacheEntryGroupCodeLengthRule(max_length=3600), WeightedCacheEntryGroupAllowedCodeRule(allowed=[]), WeightedCacheEntryGroupVisibleGuardRule(limit=0.8), WeightedCacheEntryGroupRequiredSummaryRule(message="weighted cache entry group needs this field"), WeightedCacheEntryGroupSummaryLengthRule(max_length=32)],
    )


class WeightedCacheEntryGroupStore(Protocol):
    """Keeps weighted cache entry groups by code."""

    def find(self, code: str) -> WeightedCacheEntryGroup | None: ...

    def save(self, item: WeightedCacheEntryGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCacheEntryGroup]: ...


@dataclass
class MemoryWeightedCacheEntryGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCacheEntryGroup]
    order: list[str]

    def find(self, code: str) -> WeightedCacheEntryGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCacheEntryGroup) -> None:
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

    def list(self) -> list[WeightedCacheEntryGroup]:
        out: list[WeightedCacheEntryGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cache_entry_group_store() -> WeightedCacheEntryGroupStore:
    return MemoryWeightedCacheEntryGroupStore(items={}, order=[])


@dataclass
class CachedWeightedCacheEntryGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCacheEntryGroupStore
    entries: dict[str, WeightedCacheEntryGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCacheEntryGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCacheEntryGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCacheEntryGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCacheEntryGroup]:
        return self.inner.list()


def new_cached_weighted_cache_entry_group_store(
    inner: MemoryWeightedCacheEntryGroupStore,
    ttl: int,
    clock: Clock,
) -> WeightedCacheEntryGroupStore:
    return CachedWeightedCacheEntryGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCacheEntryGroupQuery:
    """Selects weighted cache entry groups. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCacheEntryGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCacheEntryGroup]) -> list[WeightedCacheEntryGroup]:
        matched: list[WeightedCacheEntryGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cache_entry_groups(
    store: WeightedCacheEntryGroupStore,
    query: WeightedCacheEntryGroupQuery,
) -> list[WeightedCacheEntryGroup]:
    return query.apply(store.list())


class WeightedCacheEntryGroupStep(Protocol):
    """One step of the weighted cache entry group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCacheEntryGroup, value: float) -> float: ...


@dataclass
class TieredWeightedCacheEntryGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCacheEntryGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedCacheEntryGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCacheEntryGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedCacheEntryGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCacheEntryGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedCacheEntryGroupEngine:
    """Runs the weighted cache entry group steps in order and keeps a trace of each."""

    steps: list[WeightedCacheEntryGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedCacheEntryGroup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedCacheEntryGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_cache_entry_group_engine() -> WeightedCacheEntryGroupEngine:
    return WeightedCacheEntryGroupEngine(
        steps=[TieredWeightedCacheEntryGroupAdjuster(bounds=[3867.0, 4320.0, 8591.0], rates=[0.9, 0.86, 1.03]), RoundingWeightedCacheEntryGroupAdjuster(step=0.05), CapWeightedCacheEntryGroupAdjuster(cap=12683.0)],
        trace=[],
        floor=4.5,
        ceiling=2680.6,
    )


@dataclass
class WeightedCacheEntryGroupReport:
    """Totals of weighted cache entry groups by name."""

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


def build_weighted_cache_entry_group_report(
    title: str,
    items: list[WeightedCacheEntryGroup],
    clock: Clock,
) -> WeightedCacheEntryGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCacheEntryGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_cache_entry_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cache-entry-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_cache_entry_group_code(code: str) -> str:
    """Puts a weighted cache entry group code in its canonical WCEG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCEG-"):
        return clean
    return f"WCEG-{clean.replace(' ', '-')}"
