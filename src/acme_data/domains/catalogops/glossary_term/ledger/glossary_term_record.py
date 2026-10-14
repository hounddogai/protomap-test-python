"""Glossary term records: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.score.weighted_certification_draft import (
    WeightedCertificationDraft,
    weighted_certification_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class GlossaryTermRecordStatus(StrEnum):
    """Where a glossary term record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlossaryTermRecord:
    """A glossary term record as the glossary term team keeps it."""

    code: str
    name: str
    accuracy: float
    pinned: bool
    minimum: float
    external_ref: str
    grace_days: int
    batch_size: int
    status: GlossaryTermRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermRecordStatus) -> bool:
        match self.status:
            case GlossaryTermRecordStatus.DRAFT:
                match next_:
                    case GlossaryTermRecordStatus.CLOSED:
                        return True
                return False
            case GlossaryTermRecordStatus.PENDING:
                return next_ == GlossaryTermRecordStatus.ACTIVE
            case GlossaryTermRecordStatus.ACTIVE:
                return next_ == GlossaryTermRecordStatus.SUSPENDED or next_ == GlossaryTermRecordStatus.CLOSED
            case GlossaryTermRecordStatus.SUSPENDED:
                match next_:
                    case GlossaryTermRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(float(self.batch_size) + self.accuracy, 2)

    def copy(self) -> GlossaryTermRecord:
        return GlossaryTermRecord(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            pinned=self.pinned,
            minimum=self.minimum,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_record(code: str, name: str) -> GlossaryTermRecord:
    """Starts a glossary term record in status draft."""
    return GlossaryTermRecord(
        code=code,
        name=name,
        accuracy=0.0,
        pinned=False,
        minimum=0.0,
        external_ref="",
        grace_days=0,
        batch_size=0,
        status=GlossaryTermRecordStatus.DRAFT,
    )


class GlossaryTermRecordStore(Protocol):
    """Keeps glossary term records by code."""

    def find(self, code: str) -> GlossaryTermRecord | None: ...

    def save(self, item: GlossaryTermRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermRecord]: ...


@dataclass
class MemoryGlossaryTermRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermRecord]
    order: list[str]

    def find(self, code: str) -> GlossaryTermRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermRecord) -> None:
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

    def list(self) -> list[GlossaryTermRecord]:
        out: list[GlossaryTermRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_record_store() -> GlossaryTermRecordStore:
    return MemoryGlossaryTermRecordStore(items={}, order=[])


@dataclass
class CachedGlossaryTermRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermRecordStore
    entries: dict[str, GlossaryTermRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermRecord]:
        return self.inner.list()


def new_cached_glossary_term_record_store(
    inner: MemoryGlossaryTermRecordStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermRecordStore:
    return CachedGlossaryTermRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermRecordQuery:
    """Selects glossary term records. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermRecord]) -> list[GlossaryTermRecord]:
        matched: list[GlossaryTermRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_records(
    store: GlossaryTermRecordStore,
    query: GlossaryTermRecordQuery,
) -> list[GlossaryTermRecord]:
    return query.apply(store.list())


class GlossaryTermRecordFactor(Protocol):
    """One step of the glossary term record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermRecord, value: float) -> float: ...


@dataclass
class NameGlossaryTermRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlossaryTermRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlossaryTermRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlossaryTermRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlossaryTermRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlossaryTermRecordGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: GlossaryTermRecord, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentGlossaryTermRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermRecordEngine:
    """Runs the glossary term record steps in order and keeps a trace of each."""

    steps: list[GlossaryTermRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermRecord) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[GlossaryTermRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_record_engine() -> GlossaryTermRecordEngine:
    return GlossaryTermRecordEngine(
        steps=[NameGlossaryTermRecordAdjuster(factors={"online": 1.05, "north": 0.76, "west": 1.25}), TieredGlossaryTermRecordAdjuster(bounds=[4487.0, 9020.0], rates=[1.16, 1.04]), CapGlossaryTermRecordAdjuster(cap=13303.0), MinimumGlossaryTermRecordAdjuster(minimum=21.8), GlossaryTermRecordGraceDaysOffsetAdjuster(weight=1.76), PercentGlossaryTermRecordAdjuster(percent=24.2)],
        trace=[],
        floor=0.1,
        ceiling=86984.6,
    )


def normalize_glossary_term_record_code(code: str) -> str:
    """Puts a glossary term record code in its canonical GTR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTR-"):
        return clean
    return f"GTR-{clean.replace(' ', '-')}"


def glossary_term_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86804.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86804.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_glossary_term_record(score: float) -> str:
    """Names the band a glossary term record score falls in."""
    if score < 32.9:
        return "elevated"
    if score < 66.3:
        return "watch"
    if score < 91.0:
        return "medium"
    return "minimal"


def summarize_weighted_certification_drafts_for_record(items: list[WeightedCertificationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_glossary_term_records_from_draft(items: list[WeightedCertificationDraft]) -> list[GlossaryTermRecord]:
    out: list[GlossaryTermRecord] = []
    for item in items:
        derived = new_glossary_term_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_glossary_term_record(item: GlossaryTermRecord) -> float:
    return weighted_certification_draft_weight(3, True)
