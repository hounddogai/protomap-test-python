"""Cache entry adjustments: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.metric.lenient_measure_draft import (
    LenientMeasureDraft,
    lenient_measure_draft_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CacheEntryAdjustmentStatus(StrEnum):
    """Where a cache entry adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CacheEntryAdjustment:
    """The record of a cache entry adjustment and its current status."""

    code: str
    label: str
    rate: float
    source: str
    revision: int
    partition: str
    version: int
    country: str
    status: CacheEntryAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CacheEntryAdjustmentStatus) -> bool:
        match self.status:
            case CacheEntryAdjustmentStatus.PROPOSED:
                match next_:
                    case CacheEntryAdjustmentStatus.APPROVED | CacheEntryAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case CacheEntryAdjustmentStatus.APPROVED:
                return next_ == CacheEntryAdjustmentStatus.REJECTED or next_ == CacheEntryAdjustmentStatus.WITHDRAWN
            case CacheEntryAdjustmentStatus.REJECTED:
                match next_:
                    case CacheEntryAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'cache entry adjustment'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.rate - float(self.revision), 2)

    def copy(self) -> CacheEntryAdjustment:
        return CacheEntryAdjustment(
            code=self.code,
            label=self.label,
            rate=self.rate,
            source=self.source,
            revision=self.revision,
            partition=self.partition,
            version=self.version,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cache_entry_adjustment(code: str, label: str) -> CacheEntryAdjustment:
    """Starts a cache entry adjustment in status proposed."""
    return CacheEntryAdjustment(
        code=code,
        label=label,
        rate=0.0,
        source="",
        revision=0,
        partition="",
        version=0,
        country="",
        status=CacheEntryAdjustmentStatus.PROPOSED,
    )


class CacheEntryAdjustmentRule(Protocol):
    """A rule a cache entry adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryAdjustment) -> list[str]: ...


@dataclass
class CacheEntryAdjustmentRequiredSourceRule:
    message: str

    def check(self, item: CacheEntryAdjustment) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryAdjustmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryAdjustment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: CacheEntryAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAdjustmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryAdjustment) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryAdjustmentValidator:
    """Runs every rule of a cache entry adjustment."""

    rules: list[CacheEntryAdjustmentRule]

    def validate(self, item: CacheEntryAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_adjustment_validator() -> CacheEntryAdjustmentValidator:
    return CacheEntryAdjustmentValidator(
        rules=[CacheEntryAdjustmentRequiredSourceRule(message="cache entry adjustment needs an entry"), CacheEntryAdjustmentCodePrefixRule(prefix="ACM"), CacheEntryAdjustmentRevisionRangeRule(min=80, max=1000), CacheEntryAdjustmentRequiredLabelRule(message="cache entry adjustment needs this field"), CacheEntryAdjustmentVersionRangeRule(min=1000, max=3600)],
    )


class CacheEntryAdjustmentStore(Protocol):
    """Keeps cache entry adjustments by code."""

    def find(self, code: str) -> CacheEntryAdjustment | None: ...

    def save(self, item: CacheEntryAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryAdjustment]: ...


@dataclass
class MemoryCacheEntryAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryAdjustment]
    order: list[str]

    def find(self, code: str) -> CacheEntryAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryAdjustment) -> None:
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

    def list(self) -> list[CacheEntryAdjustment]:
        out: list[CacheEntryAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_adjustment_store() -> CacheEntryAdjustmentStore:
    return MemoryCacheEntryAdjustmentStore(items={}, order=[])


@dataclass
class CachedCacheEntryAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryAdjustmentStore
    entries: dict[str, CacheEntryAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryAdjustment]:
        return self.inner.list()


def new_cached_cache_entry_adjustment_store(
    inner: MemoryCacheEntryAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryAdjustmentStore:
    return CachedCacheEntryAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryAdjustmentQuery:
    """Selects cache entry adjustments. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryAdjustment]) -> list[CacheEntryAdjustment]:
        matched: list[CacheEntryAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_adjustments(
    store: CacheEntryAdjustmentStore,
    query: CacheEntryAdjustmentQuery,
) -> list[CacheEntryAdjustment]:
    return query.apply(store.list())


@dataclass
class CacheEntryAdjustmentView:
    """How screens and exports show a cache entry adjustment."""

    code: str
    label: str
    rate: str
    source_text: str
    revision_text: str
    partition: str
    version: str
    country_text: str
    status_label: str


def to_cache_entry_adjustment_view(item: CacheEntryAdjustment) -> CacheEntryAdjustmentView:
    return CacheEntryAdjustmentView(
        code=item.code,
        label=truncate(item.label, 40),
        rate=format(item.rate, ".2f"),
        source_text=item.source,
        revision_text=str(item.revision),
        partition=item.partition,
        version=str(item.version),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_adjustment_views(items: list[CacheEntryAdjustment]) -> list[CacheEntryAdjustmentView]:
    views: list[CacheEntryAdjustmentView] = []
    for item in items:
        views.append(to_cache_entry_adjustment_view(item))
    return views


def sum_cache_entry_adjustment_view(view: CacheEntryAdjustmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_revision = int(view.revision_text)
    parsed_version = int(view.version)
    return parsed_rate + float(parsed_revision) + float(parsed_version)


@dataclass
class CacheEntryAdjustmentDesk:
    """Moves cache entry adjustments through their life cycle and keeps a journal of what it did."""

    store: CacheEntryAdjustmentStore
    validator: CacheEntryAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryAdjustmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryAdjustmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cache_entry_adjustment_desk(store: CacheEntryAdjustmentStore, clock: Clock) -> CacheEntryAdjustmentDesk:
    return CacheEntryAdjustmentDesk(
        store=store,
        validator=default_cache_entry_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def cache_entry_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_cache_entry_adjustment_code(code: str) -> str:
    """Puts a cache entry adjustment code in its canonical CEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEA-"):
        return clean
    return f"CEA-{clean.replace(' ', '-')}"


def cache_entry_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52561.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52561.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_measure_drafts_for_adjustment(items: list[LenientMeasureDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_cache_entry_adjustments_from_draft(items: list[LenientMeasureDraft]) -> list[CacheEntryAdjustment]:
    out: list[CacheEntryAdjustment] = []
    for item in items:
        derived = new_cache_entry_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_cache_entry_adjustment(item: CacheEntryAdjustment) -> str:
    return lenient_measure_draft_bucket(item.weighted_volume())
