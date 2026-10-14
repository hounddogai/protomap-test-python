"""Scheduled domain batches: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDomainBatchStatus(StrEnum):
    """Where a scheduled domain batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledDomainBatch:
    """A scheduled domain batch. Its code is unique within a tenant."""

    code: str
    title: str
    starts_at: int
    model_id: str
    channel: str
    minimum: float
    status: ScheduledDomainBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDomainBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDomainBatchStatus) -> bool:
        match self.status:
            case ScheduledDomainBatchStatus.PLANNED:
                return next_ == ScheduledDomainBatchStatus.CANCELLED
            case ScheduledDomainBatchStatus.SCHEDULED:
                return next_ == ScheduledDomainBatchStatus.COMPLETED or next_ == ScheduledDomainBatchStatus.CANCELLED
            case ScheduledDomainBatchStatus.IN_PROGRESS:
                return next_ == ScheduledDomainBatchStatus.COMPLETED
            case ScheduledDomainBatchStatus.COMPLETED:
                return next_ == ScheduledDomainBatchStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledDomainBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled domain batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(self.minimum + float(self.starts_at), 2)

    def copy(self) -> ScheduledDomainBatch:
        return ScheduledDomainBatch(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            model_id=self.model_id,
            channel=self.channel,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_domain_batch(code: str, title: str) -> ScheduledDomainBatch:
    """Starts a scheduled domain batch in status planned."""
    return ScheduledDomainBatch(
        code=code,
        title=title,
        starts_at=0,
        model_id="",
        channel="",
        minimum=0.0,
        status=ScheduledDomainBatchStatus.PLANNED,
    )


class ScheduledDomainBatchRule(Protocol):
    """A rule a scheduled domain batch must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDomainBatch) -> list[str]: ...


@dataclass
class ScheduledDomainBatchCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDomainBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDomainBatchTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledDomainBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDomainBatchRequiredCodeRule:
    message: str

    def check(self, item: ScheduledDomainBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDomainBatchModelIdLengthRule:
    max_length: int

    def check(self, item: ScheduledDomainBatch) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDomainBatchRequiredTitleRule:
    message: str

    def check(self, item: ScheduledDomainBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDomainBatchValidator:
    """Runs every rule of a scheduled domain batch."""

    rules: list[ScheduledDomainBatchRule]

    def validate(self, item: ScheduledDomainBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDomainBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDomainBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_domain_batch_validator() -> ScheduledDomainBatchValidator:
    return ScheduledDomainBatchValidator(
        rules=[ScheduledDomainBatchCodePrefixRule(prefix="ACM"), ScheduledDomainBatchTitleLengthRule(max_length=3600), ScheduledDomainBatchRequiredCodeRule(message="scheduled domain batch needs an entry"), ScheduledDomainBatchModelIdLengthRule(max_length=64), ScheduledDomainBatchRequiredTitleRule(message="scheduled domain batch needs a value")],
    )


class ScheduledDomainBatchStore(Protocol):
    """Keeps scheduled domain batches by code."""

    def find(self, code: str) -> ScheduledDomainBatch | None: ...

    def save(self, item: ScheduledDomainBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDomainBatch]: ...


@dataclass
class MemoryScheduledDomainBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDomainBatch]
    order: list[str]

    def find(self, code: str) -> ScheduledDomainBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDomainBatch) -> None:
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

    def list(self) -> list[ScheduledDomainBatch]:
        out: list[ScheduledDomainBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_domain_batch_store() -> ScheduledDomainBatchStore:
    return MemoryScheduledDomainBatchStore(items={}, order=[])


@dataclass
class CachedScheduledDomainBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDomainBatchStore
    entries: dict[str, ScheduledDomainBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDomainBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDomainBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDomainBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDomainBatch]:
        return self.inner.list()


def new_cached_scheduled_domain_batch_store(
    inner: MemoryScheduledDomainBatchStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDomainBatchStore:
    return CachedScheduledDomainBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDomainBatchQuery:
    """Selects scheduled domain batches. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDomainBatch) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDomainBatch]) -> list[ScheduledDomainBatch]:
        matched: list[ScheduledDomainBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_domain_batches(
    store: ScheduledDomainBatchStore,
    query: ScheduledDomainBatchQuery,
) -> list[ScheduledDomainBatch]:
    return query.apply(store.list())


class ScheduledDomainBatchAdjuster(Protocol):
    """One step of the scheduled domain batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDomainBatch, value: float) -> float: ...


@dataclass
class MinimumScheduledDomainBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDomainBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledDomainBatchStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ScheduledDomainBatch, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapScheduledDomainBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDomainBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledDomainBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDomainBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledDomainBatchEngine:
    """Runs the scheduled domain batch steps in order and keeps a trace of each."""

    steps: list[ScheduledDomainBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledDomainBatch) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledDomainBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_domain_batch_engine(flags: Registry) -> ScheduledDomainBatchEngine:
    return ScheduledDomainBatchEngine(
        steps=[MinimumScheduledDomainBatchAdjuster(minimum=26.2), ScheduledDomainBatchStartsAtOffsetAdjuster(weight=0.46), CapScheduledDomainBatchAdjuster(cap=19725.0), FlaggedScheduledDomainBatchAdjuster(flags=flags, flag="scheduled-domain-batch-adaptive", percent=5.4)],
        trace=[],
        floor=0.4,
        ceiling=20406.4,
    )


@dataclass
class ScheduledDomainBatchReport:
    """Totals of scheduled domain batches by channel."""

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


def build_scheduled_domain_batch_report(
    title: str,
    items: list[ScheduledDomainBatch],
    clock: Clock,
) -> ScheduledDomainBatchReport:
    groups: dict[str, list[ScheduledDomainBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledDomainBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ScheduledDomainBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_domain_batch_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def scheduled_domain_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
