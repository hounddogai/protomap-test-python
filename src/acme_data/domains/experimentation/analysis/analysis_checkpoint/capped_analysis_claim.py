"""Capped analysis claims: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAnalysisClaimStatus(StrEnum):
    """Where a capped analysis claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedAnalysisClaim:
    """A capped analysis claim as the analysis team keeps it."""

    code: str
    name: str
    sample_rate: float
    freshness_hours: int
    priority: int
    budget: float
    version: int
    schema_version: int
    status: CappedAnalysisClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisClaimStatus) -> bool:
        match self.status:
            case CappedAnalysisClaimStatus.PLANNED:
                return next_ == CappedAnalysisClaimStatus.CANCELLED
            case CappedAnalysisClaimStatus.SCHEDULED:
                match next_:
                    case CappedAnalysisClaimStatus.COMPLETED | CappedAnalysisClaimStatus.CANCELLED:
                        return True
                return False
            case CappedAnalysisClaimStatus.IN_PROGRESS:
                match next_:
                    case CappedAnalysisClaimStatus.CANCELLED:
                        return True
                return False
            case CappedAnalysisClaimStatus.COMPLETED:
                match next_:
                    case CappedAnalysisClaimStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAnalysisClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'capped analysis claim'} {self.code}"

    def net_load(self) -> float:
        return round(self.sample_rate * float(self.version), 2)

    def copy(self) -> CappedAnalysisClaim:
        return CappedAnalysisClaim(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            budget=self.budget,
            version=self.version,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_analysis_claim(code: str, name: str) -> CappedAnalysisClaim:
    """Starts a capped analysis claim in status planned."""
    return CappedAnalysisClaim(
        code=code,
        name=name,
        sample_rate=0.0,
        freshness_hours=0,
        priority=0,
        budget=0.0,
        version=0,
        schema_version=0,
        status=CappedAnalysisClaimStatus.PLANNED,
    )


class CappedAnalysisClaimStore(Protocol):
    """Keeps capped analysis claims by code."""

    def find(self, code: str) -> CappedAnalysisClaim | None: ...

    def save(self, item: CappedAnalysisClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAnalysisClaim]: ...


@dataclass
class MemoryCappedAnalysisClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAnalysisClaim]
    order: list[str]

    def find(self, code: str) -> CappedAnalysisClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAnalysisClaim) -> None:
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

    def list(self) -> list[CappedAnalysisClaim]:
        out: list[CappedAnalysisClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_analysis_claim_store() -> CappedAnalysisClaimStore:
    return MemoryCappedAnalysisClaimStore(items={}, order=[])


@dataclass
class CachedCappedAnalysisClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAnalysisClaimStore
    entries: dict[str, CappedAnalysisClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAnalysisClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAnalysisClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAnalysisClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAnalysisClaim]:
        return self.inner.list()


def new_cached_capped_analysis_claim_store(
    inner: MemoryCappedAnalysisClaimStore,
    ttl: int,
    clock: Clock,
) -> CappedAnalysisClaimStore:
    return CachedCappedAnalysisClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAnalysisClaimQuery:
    """Selects capped analysis claims. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAnalysisClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAnalysisClaim]) -> list[CappedAnalysisClaim]:
        matched: list[CappedAnalysisClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_analysis_claims(
    store: CappedAnalysisClaimStore,
    query: CappedAnalysisClaimQuery,
) -> list[CappedAnalysisClaim]:
    return query.apply(store.list())


class CappedAnalysisClaimFactor(Protocol):
    """One step of the capped analysis claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAnalysisClaim, value: float) -> float: ...


@dataclass
class MinimumCappedAnalysisClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAnalysisClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCappedAnalysisClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedAnalysisClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedAnalysisClaimBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: CappedAnalysisClaim, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class TieredCappedAnalysisClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAnalysisClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameCappedAnalysisClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedAnalysisClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedAnalysisClaimEngine:
    """Runs the capped analysis claim steps in order and keeps a trace of each."""

    steps: list[CappedAnalysisClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedAnalysisClaim) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAnalysisClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_analysis_claim_engine(flags: Registry) -> CappedAnalysisClaimEngine:
    return CappedAnalysisClaimEngine(
        steps=[MinimumCappedAnalysisClaimAdjuster(minimum=16.5), FlaggedCappedAnalysisClaimAdjuster(flags=flags, flag="capped-analysis-claim-global", percent=0.6), CappedAnalysisClaimBudgetOffsetAdjuster(weight=1.95), TieredCappedAnalysisClaimAdjuster(bounds=[1052.0, 3637.0], rates=[0.93, 1.11]), NameCappedAnalysisClaimAdjuster(factors={"central": 1.15})],
        trace=[],
        floor=3.6,
        ceiling=84926.9,
    )


@dataclass
class CappedAnalysisClaimReport:
    """Totals of capped analysis claims by name."""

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


def build_capped_analysis_claim_report(
    title: str,
    items: list[CappedAnalysisClaim],
    clock: Clock,
) -> CappedAnalysisClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedAnalysisClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_analysis_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_capped_analysis_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_analysis_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_capped_analysis_claim(score: float) -> str:
    """Names the band a capped analysis claim score falls in."""
    if score < 19.7:
        return "minimal"
    if score < 93.4:
        return "medium"
    return "ok"
