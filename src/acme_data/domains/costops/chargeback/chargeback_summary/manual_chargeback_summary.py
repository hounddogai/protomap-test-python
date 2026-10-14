"""Manual chargeback summaries: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualChargebackSummaryStatus(StrEnum):
    """Where a manual chargeback summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualChargebackSummary:
    """One manual chargeback summary, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    null_ratio: float
    pinned: bool
    grace_days: int
    external_ref: str
    description: str
    rate: float
    sequence: int
    status: ManualChargebackSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackSummaryStatus) -> bool:
        match self.status:
            case ManualChargebackSummaryStatus.DRAFT:
                return next_ == ManualChargebackSummaryStatus.PENDING or next_ == ManualChargebackSummaryStatus.CLOSED
            case ManualChargebackSummaryStatus.PENDING:
                match next_:
                    case ManualChargebackSummaryStatus.CLOSED:
                        return True
                return False
            case ManualChargebackSummaryStatus.ACTIVE:
                match next_:
                    case ManualChargebackSummaryStatus.SUSPENDED | ManualChargebackSummaryStatus.CLOSED:
                        return True
                return False
            case ManualChargebackSummaryStatus.SUSPENDED:
                match next_:
                    case ManualChargebackSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualChargebackSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(self.null_ratio + self.rate, 2)

    def copy(self) -> ManualChargebackSummary:
        return ManualChargebackSummary(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            pinned=self.pinned,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            description=self.description,
            rate=self.rate,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_chargeback_summary(code: str, title: str) -> ManualChargebackSummary:
    """Starts a manual chargeback summary in status draft."""
    return ManualChargebackSummary(
        code=code,
        title=title,
        ends_at=0,
        null_ratio=0.0,
        pinned=False,
        grace_days=0,
        external_ref="",
        description="",
        rate=0.0,
        sequence=0,
        status=ManualChargebackSummaryStatus.DRAFT,
    )


class ManualChargebackSummaryRule(Protocol):
    """A rule a manual chargeback summary must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackSummary) -> list[str]: ...


@dataclass
class ManualChargebackSummaryPinnedGuardRule:
    limit: int

    def check(self, item: ManualChargebackSummary) -> list[str]:
        if item.pinned and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualChargebackSummaryRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualChargebackSummary) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualChargebackSummaryRequiredTitleRule:
    message: str

    def check(self, item: ManualChargebackSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackSummaryExternalRefLengthRule:
    max_length: int

    def check(self, item: ManualChargebackSummary) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackSummaryValidator:
    """Runs every rule of a manual chargeback summary."""

    rules: list[ManualChargebackSummaryRule]

    def validate(self, item: ManualChargebackSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualChargebackSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_summary_validator() -> ManualChargebackSummaryValidator:
    return ManualChargebackSummaryValidator(
        rules=[ManualChargebackSummaryPinnedGuardRule(limit=255), ManualChargebackSummaryRateRangeRule(min=0.7, max=2819.7), ManualChargebackSummaryRequiredTitleRule(message="manual chargeback summary needs a value"), ManualChargebackSummaryExternalRefLengthRule(max_length=3600)],
    )


class ManualChargebackSummaryStore(Protocol):
    """Keeps manual chargeback summaries by code."""

    def find(self, code: str) -> ManualChargebackSummary | None: ...

    def save(self, item: ManualChargebackSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualChargebackSummary]: ...


@dataclass
class MemoryManualChargebackSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualChargebackSummary]
    order: list[str]

    def find(self, code: str) -> ManualChargebackSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualChargebackSummary) -> None:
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

    def list(self) -> list[ManualChargebackSummary]:
        out: list[ManualChargebackSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_chargeback_summary_store() -> ManualChargebackSummaryStore:
    return MemoryManualChargebackSummaryStore(items={}, order=[])


@dataclass
class CachedManualChargebackSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualChargebackSummaryStore
    entries: dict[str, ManualChargebackSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualChargebackSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualChargebackSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualChargebackSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualChargebackSummary]:
        return self.inner.list()


def new_cached_manual_chargeback_summary_store(
    inner: MemoryManualChargebackSummaryStore,
    ttl: int,
    clock: Clock,
) -> ManualChargebackSummaryStore:
    return CachedManualChargebackSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualChargebackSummaryQuery:
    """Selects manual chargeback summaries. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualChargebackSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualChargebackSummary]) -> list[ManualChargebackSummary]:
        matched: list[ManualChargebackSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_chargeback_summaries(
    store: ManualChargebackSummaryStore,
    query: ManualChargebackSummaryQuery,
) -> list[ManualChargebackSummary]:
    return query.apply(store.list())


@dataclass
class ManualChargebackSummaryReport:
    """Totals of manual chargeback summaries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_chargeback_summary_report(
    title: str,
    items: list[ManualChargebackSummary],
    clock: Clock,
) -> ManualChargebackSummaryReport:
    groups: dict[str, list[ManualChargebackSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualChargebackSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ManualChargebackSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_chargeback_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_chargeback_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60582.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60582.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_chargeback_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_chargeback_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
