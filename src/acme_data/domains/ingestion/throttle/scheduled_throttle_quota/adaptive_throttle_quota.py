"""Adaptive throttle quotas: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveThrottleQuotaStatus(StrEnum):
    """Where a adaptive throttle quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveThrottleQuota:
    """A adaptive throttle quota. Its code is unique within a tenant."""

    code: str
    title: str
    minimum: float
    source: str
    null_ratio: float
    segment: str
    summary: str
    drift: float
    name: str
    window_days: int
    ends_at: int
    status: AdaptiveThrottleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveThrottleQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveThrottleQuotaStatus) -> bool:
        match self.status:
            case AdaptiveThrottleQuotaStatus.PLANNED:
                return next_ == AdaptiveThrottleQuotaStatus.COMPLETED
            case AdaptiveThrottleQuotaStatus.SCHEDULED:
                return next_ == AdaptiveThrottleQuotaStatus.IN_PROGRESS
            case AdaptiveThrottleQuotaStatus.IN_PROGRESS:
                return next_ == AdaptiveThrottleQuotaStatus.COMPLETED or next_ == AdaptiveThrottleQuotaStatus.CANCELLED
            case AdaptiveThrottleQuotaStatus.COMPLETED:
                return next_ == AdaptiveThrottleQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveThrottleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive throttle quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.window_days) - self.minimum, 2)

    def copy(self) -> AdaptiveThrottleQuota:
        return AdaptiveThrottleQuota(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            source=self.source,
            null_ratio=self.null_ratio,
            segment=self.segment,
            summary=self.summary,
            drift=self.drift,
            name=self.name,
            window_days=self.window_days,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_throttle_quota(code: str, title: str) -> AdaptiveThrottleQuota:
    """Starts a adaptive throttle quota in status planned."""
    return AdaptiveThrottleQuota(
        code=code,
        title=title,
        minimum=0.0,
        source="",
        null_ratio=0.0,
        segment="",
        summary="",
        drift=0.0,
        name="",
        window_days=0,
        ends_at=0,
        status=AdaptiveThrottleQuotaStatus.PLANNED,
    )


class AdaptiveThrottleQuotaRule(Protocol):
    """A rule a adaptive throttle quota must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveThrottleQuota) -> list[str]: ...


@dataclass
class AdaptiveThrottleQuotaMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveThrottleQuota) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveThrottleQuotaRequiredSourceRule:
    message: str

    def check(self, item: AdaptiveThrottleQuota) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveThrottleQuotaDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveThrottleQuota) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveThrottleQuotaCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveThrottleQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveThrottleQuotaRequiredSegmentRule:
    message: str

    def check(self, item: AdaptiveThrottleQuota) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveThrottleQuotaWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveThrottleQuota) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveThrottleQuotaValidator:
    """Runs every rule of a adaptive throttle quota."""

    rules: list[AdaptiveThrottleQuotaRule]

    def validate(self, item: AdaptiveThrottleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveThrottleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveThrottleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_throttle_quota_validator() -> AdaptiveThrottleQuotaValidator:
    return AdaptiveThrottleQuotaValidator(
        rules=[AdaptiveThrottleQuotaMinimumRangeRule(min=7.1, max=736.6), AdaptiveThrottleQuotaRequiredSourceRule(message="adaptive throttle quota needs this field"), AdaptiveThrottleQuotaDriftRangeRule(min=5.8, max=3823.3), AdaptiveThrottleQuotaCodePrefixRule(prefix="ACM"), AdaptiveThrottleQuotaRequiredSegmentRule(message="adaptive throttle quota needs this field"), AdaptiveThrottleQuotaWindowDaysRangeRule(min=16, max=3600)],
    )


class AdaptiveThrottleQuotaStore(Protocol):
    """Keeps adaptive throttle quotas by code."""

    def find(self, code: str) -> AdaptiveThrottleQuota | None: ...

    def save(self, item: AdaptiveThrottleQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveThrottleQuota]: ...


@dataclass
class MemoryAdaptiveThrottleQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveThrottleQuota]
    order: list[str]

    def find(self, code: str) -> AdaptiveThrottleQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveThrottleQuota) -> None:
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

    def list(self) -> list[AdaptiveThrottleQuota]:
        out: list[AdaptiveThrottleQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_throttle_quota_store() -> AdaptiveThrottleQuotaStore:
    return MemoryAdaptiveThrottleQuotaStore(items={}, order=[])


@dataclass
class CachedAdaptiveThrottleQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveThrottleQuotaStore
    entries: dict[str, AdaptiveThrottleQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveThrottleQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveThrottleQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveThrottleQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveThrottleQuota]:
        return self.inner.list()


def new_cached_adaptive_throttle_quota_store(
    inner: MemoryAdaptiveThrottleQuotaStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveThrottleQuotaStore:
    return CachedAdaptiveThrottleQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveThrottleQuotaQuery:
    """Selects adaptive throttle quotas. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveThrottleQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveThrottleQuota]) -> list[AdaptiveThrottleQuota]:
        matched: list[AdaptiveThrottleQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_throttle_quotas(
    store: AdaptiveThrottleQuotaStore,
    query: AdaptiveThrottleQuotaQuery,
) -> list[AdaptiveThrottleQuota]:
    return query.apply(store.list())


@dataclass
class AdaptiveThrottleQuotaReport:
    """Totals of adaptive throttle quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_throttle_quota_report(
    title: str,
    items: list[AdaptiveThrottleQuota],
    clock: Clock,
) -> AdaptiveThrottleQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveThrottleQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveThrottleQuotaManager:
    """Moves adaptive throttle quotas through their life cycle and keeps a journal of what it did."""

    store: AdaptiveThrottleQuotaStore
    validator: AdaptiveThrottleQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveThrottleQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveThrottleQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_throttle_quota_manager(
    store: AdaptiveThrottleQuotaStore,
    clock: Clock,
) -> AdaptiveThrottleQuotaManager:
    return AdaptiveThrottleQuotaManager(
        store=store,
        validator=default_adaptive_throttle_quota_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_throttle_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_adaptive_throttle_quota(score: float) -> str:
    """Names the band a adaptive throttle quota score falls in."""
    if score < 69.1:
        return "medium"
    if score < 95.1:
        return "elevated"
    if score < 98.8:
        return "critical"
    return "low"
