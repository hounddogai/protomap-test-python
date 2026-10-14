"""Legacy sync run profiles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacySyncRunProfileStatus(StrEnum):
    """Where a legacy sync run profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacySyncRunProfile:
    """A legacy sync run profile. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    starts_at: int
    revision: int
    schema_version: int
    maximum: float
    source: str
    visible: bool
    status: LegacySyncRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySyncRunProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacySyncRunProfileStatus) -> bool:
        match self.status:
            case LegacySyncRunProfileStatus.OPEN:
                return next_ == LegacySyncRunProfileStatus.REOPENED
            case LegacySyncRunProfileStatus.IN_REVIEW:
                return next_ == LegacySyncRunProfileStatus.RESOLVED or next_ == LegacySyncRunProfileStatus.ARCHIVED
            case LegacySyncRunProfileStatus.RESOLVED:
                return next_ == LegacySyncRunProfileStatus.REOPENED or next_ == LegacySyncRunProfileStatus.ARCHIVED
            case LegacySyncRunProfileStatus.REOPENED:
                match next_:
                    case LegacySyncRunProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacySyncRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy sync run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.revision) - float(self.quantity), 2)

    def copy(self) -> LegacySyncRunProfile:
        return LegacySyncRunProfile(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            starts_at=self.starts_at,
            revision=self.revision,
            schema_version=self.schema_version,
            maximum=self.maximum,
            source=self.source,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_sync_run_profile(code: str, label: str) -> LegacySyncRunProfile:
    """Starts a legacy sync run profile in status open."""
    return LegacySyncRunProfile(
        code=code,
        label=label,
        quantity=0,
        starts_at=0,
        revision=0,
        schema_version=0,
        maximum=0.0,
        source="",
        visible=False,
        status=LegacySyncRunProfileStatus.OPEN,
    )


class LegacySyncRunProfileStore(Protocol):
    """Keeps legacy sync run profiles by code."""

    def find(self, code: str) -> LegacySyncRunProfile | None: ...

    def save(self, item: LegacySyncRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacySyncRunProfile]: ...


@dataclass
class MemoryLegacySyncRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacySyncRunProfile]
    order: list[str]

    def find(self, code: str) -> LegacySyncRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacySyncRunProfile) -> None:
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

    def list(self) -> list[LegacySyncRunProfile]:
        out: list[LegacySyncRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_sync_run_profile_store() -> LegacySyncRunProfileStore:
    return MemoryLegacySyncRunProfileStore(items={}, order=[])


@dataclass
class CachedLegacySyncRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacySyncRunProfileStore
    entries: dict[str, LegacySyncRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacySyncRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacySyncRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacySyncRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacySyncRunProfile]:
        return self.inner.list()


def new_cached_legacy_sync_run_profile_store(
    inner: MemoryLegacySyncRunProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacySyncRunProfileStore:
    return CachedLegacySyncRunProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacySyncRunProfileQuery:
    """Selects legacy sync run profiles. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacySyncRunProfile) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacySyncRunProfile]) -> list[LegacySyncRunProfile]:
        matched: list[LegacySyncRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_sync_run_profiles(
    store: LegacySyncRunProfileStore,
    query: LegacySyncRunProfileQuery,
) -> list[LegacySyncRunProfile]:
    return query.apply(store.list())


class LegacySyncRunProfileAdjuster(Protocol):
    """One step of the legacy sync run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacySyncRunProfile, value: float) -> float: ...


@dataclass
class RoundingLegacySyncRunProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacySyncRunProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacySyncRunProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacySyncRunProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacySyncRunProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacySyncRunProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacySyncRunProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacySyncRunProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacySyncRunProfileEngine:
    """Runs the legacy sync run profile steps in order and keeps a trace of each."""

    steps: list[LegacySyncRunProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacySyncRunProfile) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[LegacySyncRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_sync_run_profile_engine(flags: Registry) -> LegacySyncRunProfileEngine:
    return LegacySyncRunProfileEngine(
        steps=[RoundingLegacySyncRunProfileAdjuster(step=5.0), FlaggedLegacySyncRunProfileAdjuster(flags=flags, flag="legacy-sync-run-profile-adaptive", percent=-1.8), TieredLegacySyncRunProfileAdjuster(bounds=[1852.0, 2538.0, 6992.0], rates=[1.18, 0.86, 1.12]), CapLegacySyncRunProfileAdjuster(cap=12606.0)],
        trace=[],
        floor=0.5,
        ceiling=49808.1,
    )


@dataclass
class LegacySyncRunProfileView:
    """How screens and exports show a legacy sync run profile."""

    code: str
    label: str
    quantity: str
    starts_at: str
    revision_text: str
    schema_version: str
    maximum: str
    source_text: str
    visible: str
    status_label: str


def to_legacy_sync_run_profile_view(item: LegacySyncRunProfile) -> LegacySyncRunProfileView:
    return LegacySyncRunProfileView(
        code=item.code,
        label=item.label,
        quantity=str(item.quantity),
        starts_at=str(item.starts_at),
        revision_text=str(item.revision),
        schema_version=str(item.schema_version),
        maximum=format(item.maximum, ".2f"),
        source_text=item.source,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_sync_run_profile_views(items: list[LegacySyncRunProfile]) -> list[LegacySyncRunProfileView]:
    views: list[LegacySyncRunProfileView] = []
    for item in items:
        views.append(to_legacy_sync_run_profile_view(item))
    return views


def sum_legacy_sync_run_profile_view(view: LegacySyncRunProfileView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_starts_at = int(view.starts_at)
    parsed_revision = int(view.revision_text)
    return float(parsed_quantity) + float(parsed_starts_at) + float(parsed_revision)


def legacy_sync_run_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_legacy_sync_run_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
