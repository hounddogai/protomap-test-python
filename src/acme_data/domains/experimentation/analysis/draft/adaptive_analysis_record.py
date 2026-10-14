"""Adaptive analysis records: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveAnalysisRecordStatus(StrEnum):
    """Where a adaptive analysis record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveAnalysisRecord:
    """One adaptive analysis record, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    freshness_hours: int
    dataset_id: str
    phone: str
    country: str
    contact_email: str
    attributes: dict[str, str]
    category: str
    status: AdaptiveAnalysisRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAnalysisRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAnalysisRecordStatus) -> bool:
        match self.status:
            case AdaptiveAnalysisRecordStatus.PROPOSED:
                return next_ == AdaptiveAnalysisRecordStatus.APPROVED
            case AdaptiveAnalysisRecordStatus.APPROVED:
                match next_:
                    case AdaptiveAnalysisRecordStatus.REJECTED:
                        return True
                return False
            case AdaptiveAnalysisRecordStatus.REJECTED:
                match next_:
                    case AdaptiveAnalysisRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAnalysisRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive analysis record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.sequence) - float(self.freshness_hours), 2)

    def copy(self) -> AdaptiveAnalysisRecord:
        return AdaptiveAnalysisRecord(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            freshness_hours=self.freshness_hours,
            dataset_id=self.dataset_id,
            phone=self.phone,
            country=self.country,
            contact_email=self.contact_email,
            attributes=self.attributes,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_analysis_record(code: str, name: str) -> AdaptiveAnalysisRecord:
    """Starts a adaptive analysis record in status proposed."""
    return AdaptiveAnalysisRecord(
        code=code,
        name=name,
        sequence=0,
        freshness_hours=0,
        dataset_id="",
        phone="",
        country="",
        contact_email="",
        attributes={},
        category="",
        status=AdaptiveAnalysisRecordStatus.PROPOSED,
    )


class AdaptiveAnalysisRecordStore(Protocol):
    """Keeps adaptive analysis records by code."""

    def find(self, code: str) -> AdaptiveAnalysisRecord | None: ...

    def save(self, item: AdaptiveAnalysisRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAnalysisRecord]: ...


@dataclass
class MemoryAdaptiveAnalysisRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAnalysisRecord]
    order: list[str]

    def find(self, code: str) -> AdaptiveAnalysisRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAnalysisRecord) -> None:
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

    def list(self) -> list[AdaptiveAnalysisRecord]:
        out: list[AdaptiveAnalysisRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_analysis_record_store() -> AdaptiveAnalysisRecordStore:
    return MemoryAdaptiveAnalysisRecordStore(items={}, order=[])


@dataclass
class CachedAdaptiveAnalysisRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAnalysisRecordStore
    entries: dict[str, AdaptiveAnalysisRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAnalysisRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAnalysisRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAnalysisRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAnalysisRecord]:
        return self.inner.list()


def new_cached_adaptive_analysis_record_store(
    inner: MemoryAdaptiveAnalysisRecordStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAnalysisRecordStore:
    return CachedAdaptiveAnalysisRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAnalysisRecordQuery:
    """Selects adaptive analysis records. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAnalysisRecord) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAnalysisRecord]) -> list[AdaptiveAnalysisRecord]:
        matched: list[AdaptiveAnalysisRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_analysis_records(
    store: AdaptiveAnalysisRecordStore,
    query: AdaptiveAnalysisRecordQuery,
) -> list[AdaptiveAnalysisRecord]:
    return query.apply(store.list())


class AdaptiveAnalysisRecordAdjuster(Protocol):
    """One step of the adaptive analysis record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAnalysisRecord, value: float) -> float: ...


@dataclass
class CapAdaptiveAnalysisRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveAnalysisRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveAnalysisRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveAnalysisRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveAnalysisRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveAnalysisRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryAdaptiveAnalysisRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AdaptiveAnalysisRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveAnalysisRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAnalysisRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveAnalysisRecordEngine:
    """Runs the adaptive analysis record steps in order and keeps a trace of each."""

    steps: list[AdaptiveAnalysisRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveAnalysisRecord) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveAnalysisRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_analysis_record_engine(flags: Registry) -> AdaptiveAnalysisRecordEngine:
    return AdaptiveAnalysisRecordEngine(
        steps=[CapAdaptiveAnalysisRecordAdjuster(cap=708.0), TieredAdaptiveAnalysisRecordAdjuster(bounds=[354.0, 3247.0, 5808.0], rates=[0.83, 1.09, 1.15]), FlaggedAdaptiveAnalysisRecordAdjuster(flags=flags, flag="adaptive-analysis-record-adaptive", percent=4.1), CountryAdaptiveAnalysisRecordAdjuster(factors={"online": 1.28, "retail": 0.93}), RoundingAdaptiveAnalysisRecordAdjuster(step=0.5)],
        trace=[],
        floor=4.8,
        ceiling=82183.9,
    )


@dataclass
class AdaptiveAnalysisRecordView:
    """How screens and exports show a adaptive analysis record."""

    code_text: str
    name_text: str
    sequence: str
    freshness_hours: str
    dataset_id_text: str
    phone_text: str
    country: str
    contact_email: str
    category: str
    status_label: str


def to_adaptive_analysis_record_view(item: AdaptiveAnalysisRecord) -> AdaptiveAnalysisRecordView:
    return AdaptiveAnalysisRecordView(
        code_text=item.code,
        name_text=item.name,
        sequence=str(item.sequence),
        freshness_hours=str(item.freshness_hours),
        dataset_id_text=item.dataset_id,
        phone_text=truncate(item.phone, 120),
        country=item.country,
        contact_email=item.contact_email,
        category=truncate(item.category, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_analysis_record_views(items: list[AdaptiveAnalysisRecord]) -> list[AdaptiveAnalysisRecordView]:
    views: list[AdaptiveAnalysisRecordView] = []
    for item in items:
        views.append(to_adaptive_analysis_record_view(item))
    return views


def sum_adaptive_analysis_record_view(view: AdaptiveAnalysisRecordView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_sequence) + float(parsed_freshness_hours)


def merge_adaptive_analysis_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_analysis_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61930.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61930.0:
            break
        spent += amount
        accepted += 1
    return accepted
