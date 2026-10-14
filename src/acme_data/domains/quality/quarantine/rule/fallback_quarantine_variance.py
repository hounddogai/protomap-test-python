"""Fallback quarantine variances: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackQuarantineVarianceStatus(StrEnum):
    """Where a fallback quarantine variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackQuarantineVariance:
    """A fallback quarantine variance as the quarantine team keeps it."""

    code: str
    title: str
    approved: bool
    checksum: str
    retries: int
    priority: int
    null_ratio: float
    sample_rate: float
    feature_name: str
    window_days: int
    status: FallbackQuarantineVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQuarantineVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackQuarantineVarianceStatus) -> bool:
        match self.status:
            case FallbackQuarantineVarianceStatus.PLANNED:
                match next_:
                    case FallbackQuarantineVarianceStatus.COMPLETED:
                        return True
                return False
            case FallbackQuarantineVarianceStatus.SCHEDULED:
                return next_ == FallbackQuarantineVarianceStatus.IN_PROGRESS or next_ == FallbackQuarantineVarianceStatus.CANCELLED
            case FallbackQuarantineVarianceStatus.IN_PROGRESS:
                match next_:
                    case FallbackQuarantineVarianceStatus.COMPLETED | FallbackQuarantineVarianceStatus.CANCELLED:
                        return True
                return False
            case FallbackQuarantineVarianceStatus.COMPLETED:
                match next_:
                    case FallbackQuarantineVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQuarantineVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback quarantine variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_value(self) -> float:
        return round(self.sample_rate + float(self.priority), 2)

    def copy(self) -> FallbackQuarantineVariance:
        return FallbackQuarantineVariance(
            code=self.code,
            title=self.title,
            approved=self.approved,
            checksum=self.checksum,
            retries=self.retries,
            priority=self.priority,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_quarantine_variance(code: str, title: str) -> FallbackQuarantineVariance:
    """Starts a fallback quarantine variance in status planned."""
    return FallbackQuarantineVariance(
        code=code,
        title=title,
        approved=False,
        checksum="",
        retries=0,
        priority=0,
        null_ratio=0.0,
        sample_rate=0.0,
        feature_name="",
        window_days=0,
        status=FallbackQuarantineVarianceStatus.PLANNED,
    )


class FallbackQuarantineVarianceRule(Protocol):
    """A rule a fallback quarantine variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQuarantineVariance) -> list[str]: ...


@dataclass
class FallbackQuarantineVarianceRequiredChecksumRule:
    message: str

    def check(self, item: FallbackQuarantineVariance) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQuarantineVarianceCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQuarantineVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQuarantineVarianceChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackQuarantineVariance) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQuarantineVarianceValidator:
    """Runs every rule of a fallback quarantine variance."""

    rules: list[FallbackQuarantineVarianceRule]

    def validate(self, item: FallbackQuarantineVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackQuarantineVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQuarantineVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_quarantine_variance_validator() -> FallbackQuarantineVarianceValidator:
    return FallbackQuarantineVarianceValidator(
        rules=[FallbackQuarantineVarianceRequiredChecksumRule(message="fallback quarantine variance needs a value"), FallbackQuarantineVarianceCodePrefixRule(prefix="ACM"), FallbackQuarantineVarianceChecksumLengthRule(max_length=1000)],
    )


class FallbackQuarantineVarianceStore(Protocol):
    """Keeps fallback quarantine variances by code."""

    def find(self, code: str) -> FallbackQuarantineVariance | None: ...

    def save(self, item: FallbackQuarantineVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQuarantineVariance]: ...


@dataclass
class MemoryFallbackQuarantineVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQuarantineVariance]
    order: list[str]

    def find(self, code: str) -> FallbackQuarantineVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQuarantineVariance) -> None:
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

    def list(self) -> list[FallbackQuarantineVariance]:
        out: list[FallbackQuarantineVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_quarantine_variance_store() -> FallbackQuarantineVarianceStore:
    return MemoryFallbackQuarantineVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackQuarantineVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQuarantineVarianceStore
    entries: dict[str, FallbackQuarantineVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQuarantineVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQuarantineVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQuarantineVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQuarantineVariance]:
        return self.inner.list()


def new_cached_fallback_quarantine_variance_store(
    inner: MemoryFallbackQuarantineVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackQuarantineVarianceStore:
    return CachedFallbackQuarantineVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQuarantineVarianceQuery:
    """Selects fallback quarantine variances. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQuarantineVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQuarantineVariance]) -> list[FallbackQuarantineVariance]:
        matched: list[FallbackQuarantineVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_quarantine_variances(
    store: FallbackQuarantineVarianceStore,
    query: FallbackQuarantineVarianceQuery,
) -> list[FallbackQuarantineVariance]:
    return query.apply(store.list())


@dataclass
class FallbackQuarantineVarianceView:
    """How screens and exports show a fallback quarantine variance."""

    code: str
    title: str
    approved: str
    checksum: str
    retries_text: str
    priority: str
    null_ratio: str
    sample_rate: str
    feature_name: str
    window_days_text: str
    status_label: str


def to_fallback_quarantine_variance_view(item: FallbackQuarantineVariance) -> FallbackQuarantineVarianceView:
    return FallbackQuarantineVarianceView(
        code=item.code,
        title=item.title,
        approved=f"{item.approved}",
        checksum=item.checksum,
        retries_text=str(item.retries),
        priority=str(item.priority),
        null_ratio=format(item.null_ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        feature_name=item.feature_name,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_quarantine_variance_views(
    items: list[FallbackQuarantineVariance],
) -> list[FallbackQuarantineVarianceView]:
    views: list[FallbackQuarantineVarianceView] = []
    for item in items:
        views.append(to_fallback_quarantine_variance_view(item))
    return views


def sum_fallback_quarantine_variance_view(view: FallbackQuarantineVarianceView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_priority = int(view.priority)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_retries) + float(parsed_priority) + parsed_null_ratio


@dataclass
class FallbackQuarantineVarianceReport:
    """Totals of fallback quarantine variances by title."""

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


def build_fallback_quarantine_variance_report(
    title: str,
    items: list[FallbackQuarantineVariance],
    clock: Clock,
) -> FallbackQuarantineVarianceReport:
    groups: dict[str, list[FallbackQuarantineVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackQuarantineVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return FallbackQuarantineVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackQuarantineVarianceManager:
    """Moves fallback quarantine variances through their life cycle and keeps a journal of what it did."""

    store: FallbackQuarantineVarianceStore
    validator: FallbackQuarantineVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback quarantine variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQuarantineVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback quarantine variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQuarantineVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_fallback_quarantine_variance_manager(
    store: FallbackQuarantineVarianceStore,
    clock: Clock,
) -> FallbackQuarantineVarianceManager:
    return FallbackQuarantineVarianceManager(
        store=store,
        validator=default_fallback_quarantine_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_quarantine_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_quarantine_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
