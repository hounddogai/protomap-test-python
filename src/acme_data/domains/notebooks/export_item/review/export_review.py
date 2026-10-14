"""Export reviews: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.profile.global_export_slot import global_export_slot_weight
from acme_data.domains.notebooks.export_item.profile.pending_export_profile import PendingExportProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ExportReviewStatus(StrEnum):
    """Where a export review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExportReview:
    """One export review, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    column: str
    sample_rate: float
    schema_version: int
    null_ratio: float
    status: ExportReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExportReviewStatus) -> bool:
        match self.status:
            case ExportReviewStatus.IDLE:
                return next_ == ExportReviewStatus.WARMING
            case ExportReviewStatus.WARMING:
                match next_:
                    case ExportReviewStatus.READY:
                        return True
                return False
            case ExportReviewStatus.READY:
                match next_:
                    case ExportReviewStatus.STOPPED:
                        return True
                return False
            case ExportReviewStatus.DRAINING:
                return next_ == ExportReviewStatus.STOPPED
        return False

    def move_to(self, next_: ExportReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'export review'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.sample_rate * self.null_ratio, 2)

    def copy(self) -> ExportReview:
        return ExportReview(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            column=self.column,
            sample_rate=self.sample_rate,
            schema_version=self.schema_version,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_review(code: str, label: str) -> ExportReview:
    """Starts a export review in status idle."""
    return ExportReview(
        code=code,
        label=label,
        contact_email="",
        column="",
        sample_rate=0.0,
        schema_version=0,
        null_ratio=0.0,
        status=ExportReviewStatus.IDLE,
    )


class ExportReviewStore(Protocol):
    """Keeps export reviews by code."""

    def find(self, code: str) -> ExportReview | None: ...

    def save(self, item: ExportReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportReview]: ...


@dataclass
class MemoryExportReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportReview]
    order: list[str]

    def find(self, code: str) -> ExportReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportReview) -> None:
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

    def list(self) -> list[ExportReview]:
        out: list[ExportReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_review_store() -> ExportReviewStore:
    return MemoryExportReviewStore(items={}, order=[])


@dataclass
class CachedExportReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportReviewStore
    entries: dict[str, ExportReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportReview]:
        return self.inner.list()


def new_cached_export_review_store(inner: MemoryExportReviewStore, ttl: int, clock: Clock) -> ExportReviewStore:
    return CachedExportReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportReviewQuery:
    """Selects export reviews. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportReview]) -> list[ExportReview]:
        matched: list[ExportReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_reviews(store: ExportReviewStore, query: ExportReviewQuery) -> list[ExportReview]:
    return query.apply(store.list())


class ExportReviewAdjuster(Protocol):
    """One step of the export review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportReview, value: float) -> float: ...


@dataclass
class FlaggedExportReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExportReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExportReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExportReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExportReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportReviewEngine:
    """Runs the export review steps in order and keeps a trace of each."""

    steps: list[ExportReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportReview) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_review_engine(flags: Registry) -> ExportReviewEngine:
    return ExportReviewEngine(
        steps=[FlaggedExportReviewAdjuster(flags=flags, flag="export-review-manual", percent=-8.2), RoundingExportReviewAdjuster(step=5.0), TieredExportReviewAdjuster(bounds=[7345.0, 8267.0], rates=[1.14, 1.12]), PercentExportReviewAdjuster(percent=-24.4), CapExportReviewAdjuster(cap=34776.0)],
        trace=[],
        floor=0.6,
        ceiling=26550.1,
    )


def classify_export_review(score: float) -> str:
    """Names the band a export review score falls in."""
    if score < 39.9:
        return "medium"
    if score < 62.1:
        return "critical"
    return "low"


def merge_export_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_export_profiles_for_review(items: list[PendingExportProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_export_reviews_from_profile(items: list[PendingExportProfile]) -> list[ExportReview]:
    out: list[ExportReview] = []
    for item in items:
        derived = new_export_review(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_export_review(item: ExportReview) -> float:
    return global_export_slot_weight(4, True)
