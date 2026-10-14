"""Cache entry variances: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryVarianceStatus(StrEnum):
    """Where a cache entry variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CacheEntryVariance:
    """The record of a cache entry variance and its current status."""

    code: str
    title: str
    segment: str
    amount: float
    owner_id: str
    expires_at: int
    column: str
    freshness_hours: int
    version: int
    ratio: float
    partition: str
    status: CacheEntryVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryVarianceStatus) -> bool:
        match self.status:
            case CacheEntryVarianceStatus.REQUESTED:
                match next_:
                    case CacheEntryVarianceStatus.EXPIRED:
                        return True
                return False
            case CacheEntryVarianceStatus.GRANTED:
                return next_ == CacheEntryVarianceStatus.EXPIRED
            case CacheEntryVarianceStatus.REVOKED:
                match next_:
                    case CacheEntryVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(float(self.version) * float(self.freshness_hours), 2)

    def copy(self) -> CacheEntryVariance:
        return CacheEntryVariance(
            code=self.code,
            title=self.title,
            segment=self.segment,
            amount=self.amount,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            column=self.column,
            freshness_hours=self.freshness_hours,
            version=self.version,
            ratio=self.ratio,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cache_entry_variance(code: str, title: str) -> CacheEntryVariance:
    """Starts a cache entry variance in status requested."""
    return CacheEntryVariance(
        code=code,
        title=title,
        segment="",
        amount=0.0,
        owner_id="",
        expires_at=0,
        column="",
        freshness_hours=0,
        version=0,
        ratio=0.0,
        partition="",
        status=CacheEntryVarianceStatus.REQUESTED,
    )


class CacheEntryVarianceRule(Protocol):
    """A rule a cache entry variance must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryVariance) -> list[str]: ...


@dataclass
class CacheEntryVarianceExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryVariance) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryVarianceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryVariance) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryVarianceRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryVarianceValidator:
    """Runs every rule of a cache entry variance."""

    rules: list[CacheEntryVarianceRule]

    def validate(self, item: CacheEntryVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_variance_validator() -> CacheEntryVarianceValidator:
    return CacheEntryVarianceValidator(
        rules=[CacheEntryVarianceExpiresAtRangeRule(min=16, max=1000), CacheEntryVarianceFreshnessHoursRangeRule(min=16, max=255), CacheEntryVarianceRequiredTitleRule(message="cache entry variance needs this field")],
    )


class CacheEntryVarianceStore(Protocol):
    """Keeps cache entry variances by code."""

    def find(self, code: str) -> CacheEntryVariance | None: ...

    def save(self, item: CacheEntryVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryVariance]: ...


@dataclass
class MemoryCacheEntryVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryVariance]
    order: list[str]

    def find(self, code: str) -> CacheEntryVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryVariance) -> None:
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

    def list(self) -> list[CacheEntryVariance]:
        out: list[CacheEntryVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_variance_store() -> CacheEntryVarianceStore:
    return MemoryCacheEntryVarianceStore(items={}, order=[])


@dataclass
class CachedCacheEntryVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryVarianceStore
    entries: dict[str, CacheEntryVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryVariance]:
        return self.inner.list()


def new_cached_cache_entry_variance_store(
    inner: MemoryCacheEntryVarianceStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryVarianceStore:
    return CachedCacheEntryVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryVarianceQuery:
    """Selects cache entry variances. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryVariance]) -> list[CacheEntryVariance]:
        matched: list[CacheEntryVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_variances(
    store: CacheEntryVarianceStore,
    query: CacheEntryVarianceQuery,
) -> list[CacheEntryVariance]:
    return query.apply(store.list())


@dataclass
class CacheEntryVarianceView:
    """How screens and exports show a cache entry variance."""

    code: str
    title_text: str
    segment: str
    amount: str
    owner_id: str
    expires_at: str
    column: str
    freshness_hours: str
    version: str
    ratio: str
    partition: str
    status_label: str


def to_cache_entry_variance_view(item: CacheEntryVariance) -> CacheEntryVarianceView:
    return CacheEntryVarianceView(
        code=truncate(item.code, 40),
        title_text=item.title,
        segment=item.segment,
        amount=format(item.amount, ".2f"),
        owner_id=item.owner_id,
        expires_at=str(item.expires_at),
        column=item.column,
        freshness_hours=str(item.freshness_hours),
        version=str(item.version),
        ratio=format(item.ratio, ".2f"),
        partition=truncate(item.partition, 80),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_variance_views(items: list[CacheEntryVariance]) -> list[CacheEntryVarianceView]:
    views: list[CacheEntryVarianceView] = []
    for item in items:
        views.append(to_cache_entry_variance_view(item))
    return views


def sum_cache_entry_variance_view(view: CacheEntryVarianceView) -> float:
    parsed_amount = float(view.amount)
    parsed_expires_at = int(view.expires_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_amount + float(parsed_expires_at) + float(parsed_freshness_hours)


@dataclass
class CacheEntryVarianceReport:
    """Totals of cache entry variances by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_cache_entry_variance_report(
    title: str,
    items: list[CacheEntryVariance],
    clock: Clock,
) -> CacheEntryVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntryVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryVarianceManager:
    """Moves cache entry variances through their life cycle and keeps a journal of what it did."""

    store: CacheEntryVarianceStore
    validator: CacheEntryVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryVarianceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cache_entry_variance_manager(store: CacheEntryVarianceStore, clock: Clock) -> CacheEntryVarianceManager:
    return CacheEntryVarianceManager(
        store=store,
        validator=default_cache_entry_variance_validator(),
        clock=clock,
        journal=[],
    )


def cache_entry_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_cache_entry_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
