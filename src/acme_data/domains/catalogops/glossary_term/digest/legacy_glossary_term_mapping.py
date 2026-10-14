"""Legacy glossary term mappings: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyGlossaryTermMappingStatus(StrEnum):
    """Where a legacy glossary term mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyGlossaryTermMapping:
    """The record of a legacy glossary term mapping and its current status."""

    code: str
    label: str
    external_ref: str
    accuracy: float
    rate: float
    job_id: str
    description: str
    unit: str
    status: LegacyGlossaryTermMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGlossaryTermMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyGlossaryTermMappingStatus) -> bool:
        match self.status:
            case LegacyGlossaryTermMappingStatus.CREATED:
                return next_ == LegacyGlossaryTermMappingStatus.RETIRED
            case LegacyGlossaryTermMappingStatus.VALIDATED:
                match next_:
                    case LegacyGlossaryTermMappingStatus.PUBLISHED | LegacyGlossaryTermMappingStatus.RETIRED:
                        return True
                return False
            case LegacyGlossaryTermMappingStatus.PUBLISHED:
                match next_:
                    case LegacyGlossaryTermMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyGlossaryTermMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy glossary term mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy glossary term mapping'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.accuracy + self.rate, 2)

    def copy(self) -> LegacyGlossaryTermMapping:
        return LegacyGlossaryTermMapping(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            accuracy=self.accuracy,
            rate=self.rate,
            job_id=self.job_id,
            description=self.description,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_glossary_term_mapping(code: str, label: str) -> LegacyGlossaryTermMapping:
    """Starts a legacy glossary term mapping in status created."""
    return LegacyGlossaryTermMapping(
        code=code,
        label=label,
        external_ref="",
        accuracy=0.0,
        rate=0.0,
        job_id="",
        description="",
        unit="",
        status=LegacyGlossaryTermMappingStatus.CREATED,
    )


class LegacyGlossaryTermMappingStore(Protocol):
    """Keeps legacy glossary term mappings by code."""

    def find(self, code: str) -> LegacyGlossaryTermMapping | None: ...

    def save(self, item: LegacyGlossaryTermMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGlossaryTermMapping]: ...


@dataclass
class MemoryLegacyGlossaryTermMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGlossaryTermMapping]
    order: list[str]

    def find(self, code: str) -> LegacyGlossaryTermMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGlossaryTermMapping) -> None:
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

    def list(self) -> list[LegacyGlossaryTermMapping]:
        out: list[LegacyGlossaryTermMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_glossary_term_mapping_store() -> LegacyGlossaryTermMappingStore:
    return MemoryLegacyGlossaryTermMappingStore(items={}, order=[])


@dataclass
class CachedLegacyGlossaryTermMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGlossaryTermMappingStore
    entries: dict[str, LegacyGlossaryTermMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGlossaryTermMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGlossaryTermMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGlossaryTermMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGlossaryTermMapping]:
        return self.inner.list()


def new_cached_legacy_glossary_term_mapping_store(
    inner: MemoryLegacyGlossaryTermMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyGlossaryTermMappingStore:
    return CachedLegacyGlossaryTermMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGlossaryTermMappingQuery:
    """Selects legacy glossary term mappings. Empty fields match all."""

    unit: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGlossaryTermMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGlossaryTermMapping]) -> list[LegacyGlossaryTermMapping]:
        matched: list[LegacyGlossaryTermMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_glossary_term_mappings(
    store: LegacyGlossaryTermMappingStore,
    query: LegacyGlossaryTermMappingQuery,
) -> list[LegacyGlossaryTermMapping]:
    return query.apply(store.list())


class LegacyGlossaryTermMappingStep(Protocol):
    """One step of the legacy glossary term mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGlossaryTermMapping, value: float) -> float: ...


@dataclass
class CapLegacyGlossaryTermMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyGlossaryTermMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyGlossaryTermMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyGlossaryTermMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyGlossaryTermMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyGlossaryTermMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyGlossaryTermMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyGlossaryTermMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitLegacyGlossaryTermMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LegacyGlossaryTermMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyGlossaryTermMappingEngine:
    """Runs the legacy glossary term mapping steps in order and keeps a trace of each."""

    steps: list[LegacyGlossaryTermMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyGlossaryTermMapping) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LegacyGlossaryTermMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_glossary_term_mapping_engine() -> LegacyGlossaryTermMappingEngine:
    return LegacyGlossaryTermMappingEngine(
        steps=[CapLegacyGlossaryTermMappingAdjuster(cap=31757.0), MinimumLegacyGlossaryTermMappingAdjuster(minimum=7.7), PercentLegacyGlossaryTermMappingAdjuster(percent=-10.0), TieredLegacyGlossaryTermMappingAdjuster(bounds=[3226.0, 4818.0], rates=[1.07, 1.16]), UnitLegacyGlossaryTermMappingAdjuster(factors={"north": 1.21})],
        trace=[],
        floor=3.9,
        ceiling=97601.1,
    )


@dataclass
class LegacyGlossaryTermMappingReport:
    """Totals of legacy glossary term mappings by unit."""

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


def build_legacy_glossary_term_mapping_report(
    title: str,
    items: list[LegacyGlossaryTermMapping],
    clock: Clock,
) -> LegacyGlossaryTermMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyGlossaryTermMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_glossary_term_mapping_code(code: str) -> str:
    """Puts a legacy glossary term mapping code in its canonical LGTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTM-"):
        return clean
    return f"LGTM-{clean.replace(' ', '-')}"


def merge_legacy_glossary_term_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
