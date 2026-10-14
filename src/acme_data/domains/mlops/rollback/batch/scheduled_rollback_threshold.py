"""Scheduled rollback thresholds: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_override.default_shadow_override import DefaultShadowOverride
from acme_data.domains.mlops.shadow.shadow_override.scheduled_shadow_override import (
    classify_scheduled_shadow_override,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledRollbackThresholdStatus(StrEnum):
    """Where a scheduled rollback threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledRollbackThreshold:
    """The record of a scheduled rollback threshold and its current status."""

    code: str
    label: str
    bytes_scanned: int
    grace_days: int
    checksum: str
    status: ScheduledRollbackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRollbackThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRollbackThresholdStatus) -> bool:
        match self.status:
            case ScheduledRollbackThresholdStatus.OPEN:
                return next_ == ScheduledRollbackThresholdStatus.IN_REVIEW or next_ == ScheduledRollbackThresholdStatus.RESOLVED
            case ScheduledRollbackThresholdStatus.IN_REVIEW:
                match next_:
                    case ScheduledRollbackThresholdStatus.RESOLVED | ScheduledRollbackThresholdStatus.REOPENED:
                        return True
                return False
            case ScheduledRollbackThresholdStatus.RESOLVED:
                return next_ == ScheduledRollbackThresholdStatus.REOPENED
            case ScheduledRollbackThresholdStatus.REOPENED:
                match next_:
                    case ScheduledRollbackThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRollbackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rollback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) - float(self.grace_days), 2)

    def copy(self) -> ScheduledRollbackThreshold:
        return ScheduledRollbackThreshold(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_rollback_threshold(code: str, label: str) -> ScheduledRollbackThreshold:
    """Starts a scheduled rollback threshold in status open."""
    return ScheduledRollbackThreshold(
        code=code,
        label=label,
        bytes_scanned=0,
        grace_days=0,
        checksum="",
        status=ScheduledRollbackThresholdStatus.OPEN,
    )


class ScheduledRollbackThresholdRule(Protocol):
    """A rule a scheduled rollback threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRollbackThreshold) -> list[str]: ...


@dataclass
class ScheduledRollbackThresholdBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledRollbackThreshold) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRollbackThresholdChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduledRollbackThreshold) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledRollbackThresholdAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledRollbackThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class ScheduledRollbackThresholdRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledRollbackThreshold) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRollbackThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledRollbackThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledRollbackThresholdValidator:
    """Runs every rule of a scheduled rollback threshold."""

    rules: list[ScheduledRollbackThresholdRule]

    def validate(self, item: ScheduledRollbackThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledRollbackThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRollbackThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rollback_threshold_validator() -> ScheduledRollbackThresholdValidator:
    return ScheduledRollbackThresholdValidator(
        rules=[ScheduledRollbackThresholdBytesScannedRangeRule(min=16, max=80), ScheduledRollbackThresholdChecksumLengthRule(max_length=32), ScheduledRollbackThresholdAllowedLabelRule(allowed=["adaptive"]), ScheduledRollbackThresholdRequiredChecksumRule(message="scheduled rollback threshold needs an entry"), ScheduledRollbackThresholdCodePrefixRule(prefix="Q")],
    )


class ScheduledRollbackThresholdStore(Protocol):
    """Keeps scheduled rollback thresholds by code."""

    def find(self, code: str) -> ScheduledRollbackThreshold | None: ...

    def save(self, item: ScheduledRollbackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRollbackThreshold]: ...


@dataclass
class MemoryScheduledRollbackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRollbackThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledRollbackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRollbackThreshold) -> None:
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

    def list(self) -> list[ScheduledRollbackThreshold]:
        out: list[ScheduledRollbackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_rollback_threshold_store() -> ScheduledRollbackThresholdStore:
    return MemoryScheduledRollbackThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledRollbackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRollbackThresholdStore
    entries: dict[str, ScheduledRollbackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRollbackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRollbackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRollbackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRollbackThreshold]:
        return self.inner.list()


def new_cached_scheduled_rollback_threshold_store(
    inner: MemoryScheduledRollbackThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRollbackThresholdStore:
    return CachedScheduledRollbackThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRollbackThresholdQuery:
    """Selects scheduled rollback thresholds. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRollbackThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRollbackThreshold]) -> list[ScheduledRollbackThreshold]:
        matched: list[ScheduledRollbackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_rollback_thresholds(
    store: ScheduledRollbackThresholdStore,
    query: ScheduledRollbackThresholdQuery,
) -> list[ScheduledRollbackThreshold]:
    return query.apply(store.list())


@dataclass
class ScheduledRollbackThresholdView:
    """How screens and exports show a scheduled rollback threshold."""

    code_text: str
    label: str
    bytes_scanned: str
    grace_days: str
    checksum_text: str
    status_label: str


def to_scheduled_rollback_threshold_view(item: ScheduledRollbackThreshold) -> ScheduledRollbackThresholdView:
    return ScheduledRollbackThresholdView(
        code_text=truncate(item.code, 80),
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        grace_days=str(item.grace_days),
        checksum_text=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_rollback_threshold_views(
    items: list[ScheduledRollbackThreshold],
) -> list[ScheduledRollbackThresholdView]:
    views: list[ScheduledRollbackThresholdView] = []
    for item in items:
        views.append(to_scheduled_rollback_threshold_view(item))
    return views


def sum_scheduled_rollback_threshold_view(view: ScheduledRollbackThresholdView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_bytes_scanned) + float(parsed_grace_days)


@dataclass
class ScheduledRollbackThresholdReport:
    """Totals of scheduled rollback thresholds by label."""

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


def build_scheduled_rollback_threshold_report(
    title: str,
    items: list[ScheduledRollbackThreshold],
    clock: Clock,
) -> ScheduledRollbackThresholdReport:
    groups: dict[str, list[ScheduledRollbackThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledRollbackThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ScheduledRollbackThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_rollback_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_rollback_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29493.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29493.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_shadow_overrides_for_threshold(items: list[DefaultShadowOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_rollback_thresholds_from_override(
    items: list[DefaultShadowOverride],
) -> list[ScheduledRollbackThreshold]:
    out: list[ScheduledRollbackThreshold] = []
    for item in items:
        derived = new_scheduled_rollback_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_scheduled_rollback_threshold(item: ScheduledRollbackThreshold) -> str:
    return classify_scheduled_shadow_override(item.projected_total())
