"""Batched consent groups: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.proposal.access_request_template import AccessRequestTemplate
from acme_data.domains.governance.access_request.proposal.rolling_access_request_record import (
    classify_rolling_access_request_record,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedConsentGroupStatus(StrEnum):
    """Where a batched consent group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedConsentGroup:
    """A batched consent group as the consent team keeps it."""

    code: str
    name: str
    budget: float
    updated_at: int
    channel: str
    ends_at: int
    batch_size: int
    timezone: str
    status: BatchedConsentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedConsentGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedConsentGroupStatus) -> bool:
        match self.status:
            case BatchedConsentGroupStatus.OPEN:
                return next_ == BatchedConsentGroupStatus.ARCHIVED
            case BatchedConsentGroupStatus.IN_REVIEW:
                return next_ == BatchedConsentGroupStatus.REOPENED or next_ == BatchedConsentGroupStatus.ARCHIVED
            case BatchedConsentGroupStatus.RESOLVED:
                return next_ == BatchedConsentGroupStatus.REOPENED or next_ == BatchedConsentGroupStatus.ARCHIVED
            case BatchedConsentGroupStatus.REOPENED:
                return next_ == BatchedConsentGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedConsentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched consent group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) + float(self.updated_at), 2)

    def copy(self) -> BatchedConsentGroup:
        return BatchedConsentGroup(
            code=self.code,
            name=self.name,
            budget=self.budget,
            updated_at=self.updated_at,
            channel=self.channel,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_consent_group(code: str, name: str) -> BatchedConsentGroup:
    """Starts a batched consent group in status open."""
    return BatchedConsentGroup(
        code=code,
        name=name,
        budget=0.0,
        updated_at=0,
        channel="",
        ends_at=0,
        batch_size=0,
        timezone="",
        status=BatchedConsentGroupStatus.OPEN,
    )


class BatchedConsentGroupRule(Protocol):
    """A rule a batched consent group must pass. Check returns its problems, or none."""

    def check(self, item: BatchedConsentGroup) -> list[str]: ...


@dataclass
class BatchedConsentGroupRequiredChannelRule:
    message: str

    def check(self, item: BatchedConsentGroup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConsentGroupUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedConsentGroup) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedConsentGroupTimezoneLengthRule:
    max_length: int

    def check(self, item: BatchedConsentGroup) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConsentGroupValidator:
    """Runs every rule of a batched consent group."""

    rules: list[BatchedConsentGroupRule]

    def validate(self, item: BatchedConsentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedConsentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedConsentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_consent_group_validator() -> BatchedConsentGroupValidator:
    return BatchedConsentGroupValidator(
        rules=[BatchedConsentGroupRequiredChannelRule(message="batched consent group needs a value"), BatchedConsentGroupUpdatedAtRangeRule(min=32, max=1000), BatchedConsentGroupTimezoneLengthRule(max_length=32)],
    )


class BatchedConsentGroupStore(Protocol):
    """Keeps batched consent groups by code."""

    def find(self, code: str) -> BatchedConsentGroup | None: ...

    def save(self, item: BatchedConsentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedConsentGroup]: ...


@dataclass
class MemoryBatchedConsentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedConsentGroup]
    order: list[str]

    def find(self, code: str) -> BatchedConsentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedConsentGroup) -> None:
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

    def list(self) -> list[BatchedConsentGroup]:
        out: list[BatchedConsentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_consent_group_store() -> BatchedConsentGroupStore:
    return MemoryBatchedConsentGroupStore(items={}, order=[])


@dataclass
class CachedBatchedConsentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedConsentGroupStore
    entries: dict[str, BatchedConsentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedConsentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedConsentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedConsentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedConsentGroup]:
        return self.inner.list()


def new_cached_batched_consent_group_store(
    inner: MemoryBatchedConsentGroupStore,
    ttl: int,
    clock: Clock,
) -> BatchedConsentGroupStore:
    return CachedBatchedConsentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedConsentGroupQuery:
    """Selects batched consent groups. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedConsentGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedConsentGroup]) -> list[BatchedConsentGroup]:
        matched: list[BatchedConsentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_consent_groups(
    store: BatchedConsentGroupStore,
    query: BatchedConsentGroupQuery,
) -> list[BatchedConsentGroup]:
    return query.apply(store.list())


class BatchedConsentGroupAdjuster(Protocol):
    """One step of the batched consent group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedConsentGroup, value: float) -> float: ...


@dataclass
class CapBatchedConsentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedConsentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedConsentGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedConsentGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelBatchedConsentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedConsentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedConsentGroupEngine:
    """Runs the batched consent group steps in order and keeps a trace of each."""

    steps: list[BatchedConsentGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedConsentGroup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedConsentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_consent_group_engine() -> BatchedConsentGroupEngine:
    return BatchedConsentGroupEngine(
        steps=[CapBatchedConsentGroupAdjuster(cap=22851.0), PercentBatchedConsentGroupAdjuster(percent=2.2), ChannelBatchedConsentGroupAdjuster(factors={"north": 0.95, "retail": 0.71, "west": 1.19})],
        trace=[],
        floor=3.1,
        ceiling=67681.3,
    )


@dataclass
class BatchedConsentGroupReport:
    """Totals of batched consent groups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_batched_consent_group_report(
    title: str,
    items: list[BatchedConsentGroup],
    clock: Clock,
) -> BatchedConsentGroupReport:
    groups: dict[str, list[BatchedConsentGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedConsentGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return BatchedConsentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_consent_group_code(code: str) -> str:
    """Puts a batched consent group code in its canonical BCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCG-"):
        return clean
    return f"BCG-{clean.replace(' ', '-')}"


def batched_consent_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_access_request_templates_for_group(items: list[AccessRequestTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_batched_consent_groups_from_template(items: list[AccessRequestTemplate]) -> list[BatchedConsentGroup]:
    out: list[BatchedConsentGroup] = []
    for item in items:
        derived = new_batched_consent_group(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_batched_consent_group(item: BatchedConsentGroup) -> str:
    return classify_rolling_access_request_record(item.projected_volume())
