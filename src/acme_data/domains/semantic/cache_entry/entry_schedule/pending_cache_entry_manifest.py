"""Pending cache entry manifests: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingCacheEntryManifestStatus(StrEnum):
    """Where a pending cache entry manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingCacheEntryManifest:
    """The record of a pending cache entry manifest and its current status."""

    code: str
    label: str
    budget: float
    sample_rate: float
    phone: str
    accuracy: float
    status: PendingCacheEntryManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntryManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntryManifestStatus) -> bool:
        match self.status:
            case PendingCacheEntryManifestStatus.DRAFT:
                match next_:
                    case PendingCacheEntryManifestStatus.ACTIVE | PendingCacheEntryManifestStatus.CLOSED:
                        return True
                return False
            case PendingCacheEntryManifestStatus.PENDING:
                match next_:
                    case PendingCacheEntryManifestStatus.ACTIVE:
                        return True
                return False
            case PendingCacheEntryManifestStatus.ACTIVE:
                return next_ == PendingCacheEntryManifestStatus.SUSPENDED or next_ == PendingCacheEntryManifestStatus.CLOSED
            case PendingCacheEntryManifestStatus.SUSPENDED:
                return next_ == PendingCacheEntryManifestStatus.CLOSED
        return False

    def move_to(self, next_: PendingCacheEntryManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(self.budget + self.sample_rate, 2)

    def copy(self) -> PendingCacheEntryManifest:
        return PendingCacheEntryManifest(
            code=self.code,
            label=self.label,
            budget=self.budget,
            sample_rate=self.sample_rate,
            phone=self.phone,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_cache_entry_manifest(code: str, label: str) -> PendingCacheEntryManifest:
    """Starts a pending cache entry manifest in status draft."""
    return PendingCacheEntryManifest(
        code=code,
        label=label,
        budget=0.0,
        sample_rate=0.0,
        phone="",
        accuracy=0.0,
        status=PendingCacheEntryManifestStatus.DRAFT,
    )


class PendingCacheEntryManifestRule(Protocol):
    """A rule a pending cache entry manifest must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntryManifest) -> list[str]: ...


@dataclass
class PendingCacheEntryManifestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingCacheEntryManifest) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCacheEntryManifestLabelLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntryManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntryManifestRequiredCodeRule:
    message: str

    def check(self, item: PendingCacheEntryManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryManifestAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: PendingCacheEntryManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is above maximum"]
        return []


@dataclass
class PendingCacheEntryManifestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PendingCacheEntryManifest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCacheEntryManifestValidator:
    """Runs every rule of a pending cache entry manifest."""

    rules: list[PendingCacheEntryManifestRule]

    def validate(self, item: PendingCacheEntryManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCacheEntryManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntryManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_manifest_validator() -> PendingCacheEntryManifestValidator:
    return PendingCacheEntryManifestValidator(
        rules=[PendingCacheEntryManifestAccuracyRangeRule(min=8.7, max=2442.5), PendingCacheEntryManifestLabelLengthRule(max_length=32), PendingCacheEntryManifestRequiredCodeRule(message="pending cache entry manifest needs an entry"), PendingCacheEntryManifestAllowedPhoneRule(allowed=["pending"]), PendingCacheEntryManifestBudgetRangeRule(min=8.7, max=2458.8)],
    )


class PendingCacheEntryManifestStore(Protocol):
    """Keeps pending cache entry manifests by code."""

    def find(self, code: str) -> PendingCacheEntryManifest | None: ...

    def save(self, item: PendingCacheEntryManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCacheEntryManifest]: ...


@dataclass
class MemoryPendingCacheEntryManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCacheEntryManifest]
    order: list[str]

    def find(self, code: str) -> PendingCacheEntryManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCacheEntryManifest) -> None:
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

    def list(self) -> list[PendingCacheEntryManifest]:
        out: list[PendingCacheEntryManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cache_entry_manifest_store() -> PendingCacheEntryManifestStore:
    return MemoryPendingCacheEntryManifestStore(items={}, order=[])


@dataclass
class CachedPendingCacheEntryManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCacheEntryManifestStore
    entries: dict[str, PendingCacheEntryManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCacheEntryManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCacheEntryManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCacheEntryManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCacheEntryManifest]:
        return self.inner.list()


def new_cached_pending_cache_entry_manifest_store(
    inner: MemoryPendingCacheEntryManifestStore,
    ttl: int,
    clock: Clock,
) -> PendingCacheEntryManifestStore:
    return CachedPendingCacheEntryManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCacheEntryManifestQuery:
    """Selects pending cache entry manifests. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCacheEntryManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCacheEntryManifest]) -> list[PendingCacheEntryManifest]:
        matched: list[PendingCacheEntryManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cache_entry_manifests(
    store: PendingCacheEntryManifestStore,
    query: PendingCacheEntryManifestQuery,
) -> list[PendingCacheEntryManifest]:
    return query.apply(store.list())


@dataclass
class PendingCacheEntryManifestView:
    """How screens and exports show a pending cache entry manifest."""

    code: str
    label_text: str
    budget: str
    sample_rate: str
    phone: str
    accuracy: str
    status_label: str


def to_pending_cache_entry_manifest_view(item: PendingCacheEntryManifest) -> PendingCacheEntryManifestView:
    return PendingCacheEntryManifestView(
        code=item.code,
        label_text=truncate(item.label, 80),
        budget=format(item.budget, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        phone=truncate(item.phone, 120),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_cache_entry_manifest_views(
    items: list[PendingCacheEntryManifest],
) -> list[PendingCacheEntryManifestView]:
    views: list[PendingCacheEntryManifestView] = []
    for item in items:
        views.append(to_pending_cache_entry_manifest_view(item))
    return views


def sum_pending_cache_entry_manifest_view(view: PendingCacheEntryManifestView) -> float:
    parsed_budget = float(view.budget)
    parsed_sample_rate = float(view.sample_rate)
    parsed_accuracy = float(view.accuracy)
    return parsed_budget + parsed_sample_rate + parsed_accuracy


@dataclass
class PendingCacheEntryManifestReport:
    """Totals of pending cache entry manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_cache_entry_manifest_report(
    title: str,
    items: list[PendingCacheEntryManifest],
    clock: Clock,
) -> PendingCacheEntryManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingCacheEntryManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingCacheEntryManifestCoordinator:
    """Moves pending cache entry manifests through their life cycle and keeps a journal of what it did."""

    store: PendingCacheEntryManifestStore
    validator: PendingCacheEntryManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCacheEntryManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCacheEntryManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_cache_entry_manifest_coordinator(
    store: PendingCacheEntryManifestStore,
    clock: Clock,
) -> PendingCacheEntryManifestCoordinator:
    return PendingCacheEntryManifestCoordinator(
        store=store,
        validator=default_pending_cache_entry_manifest_validator(),
        clock=clock,
        journal=[],
    )


def merge_pending_cache_entry_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_cache_entry_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_cache_entry_manifest(score: float) -> str:
    """Names the band a pending cache entry manifest score falls in."""
    if score < 50.0:
        return "watch"
    if score < 52.2:
        return "high"
    if score < 89.3:
        return "elevated"
    return "medium"


def pending_cache_entry_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
