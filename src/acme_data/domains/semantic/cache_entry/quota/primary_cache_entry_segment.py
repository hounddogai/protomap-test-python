"""Primary cache entry segments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_schedule.pending_cache_entry_manifest import (
    PendingCacheEntryManifest,
    classify_pending_cache_entry_manifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryCacheEntrySegmentStatus(StrEnum):
    """Where a primary cache entry segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryCacheEntrySegment:
    """One primary cache entry segment, with what the planners need to act on it."""

    code: str
    title: str
    pinned: bool
    contact_email: str
    margin: float
    label: str
    created_at: int
    version: int
    status: PrimaryCacheEntrySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCacheEntrySegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryCacheEntrySegmentStatus) -> bool:
        match self.status:
            case PrimaryCacheEntrySegmentStatus.PROPOSED:
                return next_ == PrimaryCacheEntrySegmentStatus.WITHDRAWN
            case PrimaryCacheEntrySegmentStatus.APPROVED:
                return next_ == PrimaryCacheEntrySegmentStatus.REJECTED
            case PrimaryCacheEntrySegmentStatus.REJECTED:
                return next_ == PrimaryCacheEntrySegmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryCacheEntrySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cache entry segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_value(self) -> float:
        return round(float(self.created_at) + self.margin, 2)

    def copy(self) -> PrimaryCacheEntrySegment:
        return PrimaryCacheEntrySegment(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            contact_email=self.contact_email,
            margin=self.margin,
            label=self.label,
            created_at=self.created_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_cache_entry_segment(code: str, title: str) -> PrimaryCacheEntrySegment:
    """Starts a primary cache entry segment in status proposed."""
    return PrimaryCacheEntrySegment(
        code=code,
        title=title,
        pinned=False,
        contact_email="",
        margin=0.0,
        label="",
        created_at=0,
        version=0,
        status=PrimaryCacheEntrySegmentStatus.PROPOSED,
    )


class PrimaryCacheEntrySegmentRule(Protocol):
    """A rule a primary cache entry segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCacheEntrySegment) -> list[str]: ...


@dataclass
class PrimaryCacheEntrySegmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCacheEntrySegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCacheEntrySegmentRequiredLabelRule:
    message: str

    def check(self, item: PrimaryCacheEntrySegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCacheEntrySegmentLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryCacheEntrySegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCacheEntrySegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PrimaryCacheEntrySegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class PrimaryCacheEntrySegmentValidator:
    """Runs every rule of a primary cache entry segment."""

    rules: list[PrimaryCacheEntrySegmentRule]

    def validate(self, item: PrimaryCacheEntrySegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCacheEntrySegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCacheEntrySegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cache_entry_segment_validator() -> PrimaryCacheEntrySegmentValidator:
    return PrimaryCacheEntrySegmentValidator(
        rules=[PrimaryCacheEntrySegmentRequiredCodeRule(message="primary cache entry segment needs a value"), PrimaryCacheEntrySegmentRequiredLabelRule(message="primary cache entry segment needs a value"), PrimaryCacheEntrySegmentLabelLengthRule(max_length=3600), PrimaryCacheEntrySegmentAllowedTitleRule(allowed=[])],
    )


class PrimaryCacheEntrySegmentStore(Protocol):
    """Keeps primary cache entry segments by code."""

    def find(self, code: str) -> PrimaryCacheEntrySegment | None: ...

    def save(self, item: PrimaryCacheEntrySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCacheEntrySegment]: ...


@dataclass
class MemoryPrimaryCacheEntrySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCacheEntrySegment]
    order: list[str]

    def find(self, code: str) -> PrimaryCacheEntrySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCacheEntrySegment) -> None:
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

    def list(self) -> list[PrimaryCacheEntrySegment]:
        out: list[PrimaryCacheEntrySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cache_entry_segment_store() -> PrimaryCacheEntrySegmentStore:
    return MemoryPrimaryCacheEntrySegmentStore(items={}, order=[])


@dataclass
class CachedPrimaryCacheEntrySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCacheEntrySegmentStore
    entries: dict[str, PrimaryCacheEntrySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCacheEntrySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCacheEntrySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCacheEntrySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCacheEntrySegment]:
        return self.inner.list()


def new_cached_primary_cache_entry_segment_store(
    inner: MemoryPrimaryCacheEntrySegmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCacheEntrySegmentStore:
    return CachedPrimaryCacheEntrySegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCacheEntrySegmentQuery:
    """Selects primary cache entry segments. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCacheEntrySegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCacheEntrySegment]) -> list[PrimaryCacheEntrySegment]:
        matched: list[PrimaryCacheEntrySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cache_entry_segments(
    store: PrimaryCacheEntrySegmentStore,
    query: PrimaryCacheEntrySegmentQuery,
) -> list[PrimaryCacheEntrySegment]:
    return query.apply(store.list())


class PrimaryCacheEntrySegmentModifier(Protocol):
    """One step of the primary cache entry segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCacheEntrySegment, value: float) -> float: ...


@dataclass
class PercentPrimaryCacheEntrySegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCacheEntrySegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryCacheEntrySegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCacheEntrySegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryCacheEntrySegmentMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: PrimaryCacheEntrySegment, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumPrimaryCacheEntrySegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCacheEntrySegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryCacheEntrySegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCacheEntrySegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryCacheEntrySegmentEngine:
    """Runs the primary cache entry segment steps in order and keeps a trace of each."""

    steps: list[PrimaryCacheEntrySegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryCacheEntrySegment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryCacheEntrySegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_cache_entry_segment_engine() -> PrimaryCacheEntrySegmentEngine:
    return PrimaryCacheEntrySegmentEngine(
        steps=[PercentPrimaryCacheEntrySegmentAdjuster(percent=20.9), TieredPrimaryCacheEntrySegmentAdjuster(bounds=[2947.0, 6645.0, 7773.0], rates=[1.15, 0.88, 1.0]), PrimaryCacheEntrySegmentMarginOffsetAdjuster(weight=1.19), MinimumPrimaryCacheEntrySegmentAdjuster(minimum=15.1), RoundingPrimaryCacheEntrySegmentAdjuster(step=5.0)],
        trace=[],
        floor=3.7,
        ceiling=62644.9,
    )


@dataclass
class PrimaryCacheEntrySegmentView:
    """How screens and exports show a primary cache entry segment."""

    code_text: str
    title_text: str
    pinned: str
    contact_email: str
    margin_text: str
    label: str
    created_at: str
    version: str
    status_label: str


def to_primary_cache_entry_segment_view(item: PrimaryCacheEntrySegment) -> PrimaryCacheEntrySegmentView:
    return PrimaryCacheEntrySegmentView(
        code_text=item.code,
        title_text=truncate(item.title, 80),
        pinned=f"{item.pinned}",
        contact_email=item.contact_email,
        margin_text=format(item.margin, ".2f"),
        label=truncate(item.label, 120),
        created_at=str(item.created_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_primary_cache_entry_segment_views(
    items: list[PrimaryCacheEntrySegment],
) -> list[PrimaryCacheEntrySegmentView]:
    views: list[PrimaryCacheEntrySegmentView] = []
    for item in items:
        views.append(to_primary_cache_entry_segment_view(item))
    return views


def sum_primary_cache_entry_segment_view(view: PrimaryCacheEntrySegmentView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_created_at = int(view.created_at)
    parsed_version = int(view.version)
    return parsed_margin + float(parsed_created_at) + float(parsed_version)


@dataclass
class PrimaryCacheEntrySegmentManager:
    """Moves primary cache entry segments through their life cycle and keeps a journal of what it did."""

    store: PrimaryCacheEntrySegmentStore
    validator: PrimaryCacheEntrySegmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryCacheEntrySegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cache entry segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCacheEntrySegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cache entry segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCacheEntrySegmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cache entry segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_cache_entry_segment_manager(
    store: PrimaryCacheEntrySegmentStore,
    clock: Clock,
) -> PrimaryCacheEntrySegmentManager:
    return PrimaryCacheEntrySegmentManager(
        store=store,
        validator=default_primary_cache_entry_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_cache_entry_segment_engine(),
    )


def merge_primary_cache_entry_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_cache_entry_segment_code(code: str) -> str:
    """Puts a primary cache entry segment code in its canonical PCES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCES-"):
        return clean
    return f"PCES-{clean.replace(' ', '-')}"


def summarize_pending_cache_entry_manifests_for_segment(items: list[PendingCacheEntryManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_primary_cache_entry_segments_from_manifest(
    items: list[PendingCacheEntryManifest],
) -> list[PrimaryCacheEntrySegment]:
    out: list[PrimaryCacheEntrySegment] = []
    for item in items:
        derived = new_primary_cache_entry_segment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_primary_cache_entry_segment(item: PrimaryCacheEntrySegment) -> str:
    return classify_pending_cache_entry_manifest(item.net_value())
