"""Fallback export thresholds: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.override_item.notebook_request import NotebookRequest
from acme_data.domains.notebooks.notebook.override_item.scheduled_notebook_proposal import (
    normalize_scheduled_notebook_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExportThresholdStatus(StrEnum):
    """Where a fallback export threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackExportThreshold:
    """A fallback export threshold as the export team keeps it."""

    code: str
    label: str
    grace_days: int
    channel: str
    job_id: str
    starts_at: int
    window_days: int
    category: str
    bytes_scanned: int
    status: FallbackExportThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExportThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackExportThresholdStatus) -> bool:
        match self.status:
            case FallbackExportThresholdStatus.REQUESTED:
                match next_:
                    case FallbackExportThresholdStatus.GRANTED | FallbackExportThresholdStatus.EXPIRED:
                        return True
                return False
            case FallbackExportThresholdStatus.GRANTED:
                return next_ == FallbackExportThresholdStatus.REVOKED or next_ == FallbackExportThresholdStatus.EXPIRED
            case FallbackExportThresholdStatus.REVOKED:
                return next_ == FallbackExportThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackExportThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback export threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'fallback export threshold'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) + float(self.starts_at), 2)

    def copy(self) -> FallbackExportThreshold:
        return FallbackExportThreshold(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            channel=self.channel,
            job_id=self.job_id,
            starts_at=self.starts_at,
            window_days=self.window_days,
            category=self.category,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_export_threshold(code: str, label: str) -> FallbackExportThreshold:
    """Starts a fallback export threshold in status requested."""
    return FallbackExportThreshold(
        code=code,
        label=label,
        grace_days=0,
        channel="",
        job_id="",
        starts_at=0,
        window_days=0,
        category="",
        bytes_scanned=0,
        status=FallbackExportThresholdStatus.REQUESTED,
    )


class FallbackExportThresholdRule(Protocol):
    """A rule a fallback export threshold must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExportThreshold) -> list[str]: ...


@dataclass
class FallbackExportThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExportThreshold) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExportThresholdLabelLengthRule:
    max_length: int

    def check(self, item: FallbackExportThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExportThresholdStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExportThreshold) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FallbackExportThresholdRequiredCodeRule:
    message: str

    def check(self, item: FallbackExportThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExportThresholdChannelLengthRule:
    max_length: int

    def check(self, item: FallbackExportThreshold) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExportThresholdGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackExportThreshold) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class FallbackExportThresholdValidator:
    """Runs every rule of a fallback export threshold."""

    rules: list[FallbackExportThresholdRule]

    def validate(self, item: FallbackExportThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackExportThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExportThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_export_threshold_validator() -> FallbackExportThresholdValidator:
    return FallbackExportThresholdValidator(
        rules=[FallbackExportThresholdWindowDaysRangeRule(min=120, max=86400), FallbackExportThresholdLabelLengthRule(max_length=86400), FallbackExportThresholdStartsAtRangeRule(min=64, max=80), FallbackExportThresholdRequiredCodeRule(message="fallback export threshold needs an entry"), FallbackExportThresholdChannelLengthRule(max_length=255), FallbackExportThresholdGraceDaysRangeRule(min=16, max=80)],
    )


class FallbackExportThresholdStore(Protocol):
    """Keeps fallback export thresholds by code."""

    def find(self, code: str) -> FallbackExportThreshold | None: ...

    def save(self, item: FallbackExportThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExportThreshold]: ...


@dataclass
class MemoryFallbackExportThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExportThreshold]
    order: list[str]

    def find(self, code: str) -> FallbackExportThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExportThreshold) -> None:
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

    def list(self) -> list[FallbackExportThreshold]:
        out: list[FallbackExportThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_export_threshold_store() -> FallbackExportThresholdStore:
    return MemoryFallbackExportThresholdStore(items={}, order=[])


@dataclass
class CachedFallbackExportThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExportThresholdStore
    entries: dict[str, FallbackExportThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExportThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExportThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExportThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExportThreshold]:
        return self.inner.list()


def new_cached_fallback_export_threshold_store(
    inner: MemoryFallbackExportThresholdStore,
    ttl: int,
    clock: Clock,
) -> FallbackExportThresholdStore:
    return CachedFallbackExportThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExportThresholdQuery:
    """Selects fallback export thresholds. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExportThreshold) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExportThreshold]) -> list[FallbackExportThreshold]:
        matched: list[FallbackExportThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_export_thresholds(
    store: FallbackExportThresholdStore,
    query: FallbackExportThresholdQuery,
) -> list[FallbackExportThreshold]:
    return query.apply(store.list())


class FallbackExportThresholdStep(Protocol):
    """One step of the fallback export threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExportThreshold, value: float) -> float: ...


@dataclass
class PercentFallbackExportThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackExportThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackExportThresholdStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: FallbackExportThreshold, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class ChannelFallbackExportThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackExportThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFallbackExportThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExportThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackExportThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExportThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackExportThresholdEngine:
    """Runs the fallback export threshold steps in order and keeps a trace of each."""

    steps: list[FallbackExportThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackExportThreshold) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[FallbackExportThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_export_threshold_engine() -> FallbackExportThresholdEngine:
    return FallbackExportThresholdEngine(
        steps=[PercentFallbackExportThresholdAdjuster(percent=-5.9), FallbackExportThresholdStartsAtOffsetAdjuster(weight=0.75), ChannelFallbackExportThresholdAdjuster(factors={"west": 0.8, "east": 1.24, "north": 0.99}), CapFallbackExportThresholdAdjuster(cap=28839.0), MinimumFallbackExportThresholdAdjuster(minimum=7.0)],
        trace=[],
        floor=0.6,
        ceiling=9590.1,
    )


@dataclass
class FallbackExportThresholdReport:
    """Totals of fallback export thresholds by channel."""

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


def build_fallback_export_threshold_report(
    title: str,
    items: list[FallbackExportThreshold],
    clock: Clock,
) -> FallbackExportThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackExportThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_export_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_export_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def fallback_export_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_notebook_requests_for_threshold(items: list[NotebookRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_fallback_export_thresholds_from_request(items: list[NotebookRequest]) -> list[FallbackExportThreshold]:
    out: list[FallbackExportThreshold] = []
    for item in items:
        derived = new_fallback_export_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_fallback_export_threshold(item: FallbackExportThreshold) -> str:
    return normalize_scheduled_notebook_proposal_code(item.code)
