"""Capped expectation scores: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedExpectationScoreStatus(StrEnum):
    """Where a capped expectation score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedExpectationScore:
    """The record of a capped expectation score and its current status."""

    code: str
    name: str
    unit: str
    schema_version: int
    segment: str
    notes: str
    bytes_scanned: int
    status: CappedExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExpectationScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedExpectationScoreStatus) -> bool:
        match self.status:
            case CappedExpectationScoreStatus.OPEN:
                match next_:
                    case CappedExpectationScoreStatus.REOPENED:
                        return True
                return False
            case CappedExpectationScoreStatus.IN_REVIEW:
                match next_:
                    case CappedExpectationScoreStatus.RESOLVED | CappedExpectationScoreStatus.ARCHIVED:
                        return True
                return False
            case CappedExpectationScoreStatus.RESOLVED:
                match next_:
                    case CappedExpectationScoreStatus.REOPENED | CappedExpectationScoreStatus.ARCHIVED:
                        return True
                return False
            case CappedExpectationScoreStatus.REOPENED:
                return next_ == CappedExpectationScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'capped expectation score'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) * float(self.schema_version), 2)

    def copy(self) -> CappedExpectationScore:
        return CappedExpectationScore(
            code=self.code,
            name=self.name,
            unit=self.unit,
            schema_version=self.schema_version,
            segment=self.segment,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_expectation_score(code: str, name: str) -> CappedExpectationScore:
    """Starts a capped expectation score in status open."""
    return CappedExpectationScore(
        code=code,
        name=name,
        unit="",
        schema_version=0,
        segment="",
        notes="",
        bytes_scanned=0,
        status=CappedExpectationScoreStatus.OPEN,
    )


class CappedExpectationScoreStore(Protocol):
    """Keeps capped expectation scores by code."""

    def find(self, code: str) -> CappedExpectationScore | None: ...

    def save(self, item: CappedExpectationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExpectationScore]: ...


@dataclass
class MemoryCappedExpectationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExpectationScore]
    order: list[str]

    def find(self, code: str) -> CappedExpectationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExpectationScore) -> None:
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

    def list(self) -> list[CappedExpectationScore]:
        out: list[CappedExpectationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_expectation_score_store() -> CappedExpectationScoreStore:
    return MemoryCappedExpectationScoreStore(items={}, order=[])


@dataclass
class CachedCappedExpectationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExpectationScoreStore
    entries: dict[str, CappedExpectationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExpectationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExpectationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExpectationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExpectationScore]:
        return self.inner.list()


def new_cached_capped_expectation_score_store(
    inner: MemoryCappedExpectationScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedExpectationScoreStore:
    return CachedCappedExpectationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExpectationScoreQuery:
    """Selects capped expectation scores. Empty fields match all."""

    unit: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExpectationScore) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExpectationScore]) -> list[CappedExpectationScore]:
        matched: list[CappedExpectationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_expectation_scores(
    store: CappedExpectationScoreStore,
    query: CappedExpectationScoreQuery,
) -> list[CappedExpectationScore]:
    return query.apply(store.list())


class CappedExpectationScoreModifier(Protocol):
    """One step of the capped expectation score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExpectationScore, value: float) -> float: ...


@dataclass
class UnitCappedExpectationScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedExpectationScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedExpectationScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedExpectationScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedExpectationScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedExpectationScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedExpectationScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedExpectationScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedExpectationScoreEngine:
    """Runs the capped expectation score steps in order and keeps a trace of each."""

    steps: list[CappedExpectationScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedExpectationScore) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedExpectationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_expectation_score_engine() -> CappedExpectationScoreEngine:
    return CappedExpectationScoreEngine(
        steps=[UnitCappedExpectationScoreAdjuster(factors={"west": 1.08}), MinimumCappedExpectationScoreAdjuster(minimum=45.0), TieredCappedExpectationScoreAdjuster(bounds=[1689.0, 2553.0, 9819.0], rates=[0.85, 1.06, 1.05]), PercentCappedExpectationScoreAdjuster(percent=-23.5)],
        trace=[],
        floor=3.5,
        ceiling=28927.1,
    )


@dataclass
class CappedExpectationScoreView:
    """How screens and exports show a capped expectation score."""

    code: str
    name: str
    unit_text: str
    schema_version: str
    segment: str
    notes_text: str
    bytes_scanned: str
    status_label: str


def to_capped_expectation_score_view(item: CappedExpectationScore) -> CappedExpectationScoreView:
    return CappedExpectationScoreView(
        code=truncate(item.code, 80),
        name=item.name,
        unit_text=item.unit,
        schema_version=str(item.schema_version),
        segment=item.segment,
        notes_text=item.notes,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_capped_expectation_score_views(items: list[CappedExpectationScore]) -> list[CappedExpectationScoreView]:
    views: list[CappedExpectationScoreView] = []
    for item in items:
        views.append(to_capped_expectation_score_view(item))
    return views


def sum_capped_expectation_score_view(view: CappedExpectationScoreView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_schema_version) + float(parsed_bytes_scanned)


@dataclass
class CappedExpectationScoreReport:
    """Totals of capped expectation scores by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_expectation_score_report(
    title: str,
    items: list[CappedExpectationScore],
    clock: Clock,
) -> CappedExpectationScoreReport:
    groups: dict[str, list[CappedExpectationScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedExpectationScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return CappedExpectationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_expectation_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_expectation_score(score: float) -> str:
    """Names the band a capped expectation score score falls in."""
    if score < 11.0:
        return "high"
    if score < 20.0:
        return "critical"
    if score < 29.1:
        return "low"
    return "ok"
