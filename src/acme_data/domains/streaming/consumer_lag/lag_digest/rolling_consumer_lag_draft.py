"""Rolling consumer lag drafts: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_manifest.rolling_consumer_lag_proposal import (
    RollingConsumerLagProposal,
)
from acme_data.domains.streaming.consumer_lag.lag_manifest.seasonal_consumer_lag_manifest import (
    normalize_seasonal_consumer_lag_manifest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingConsumerLagDraftStatus(StrEnum):
    """Where a rolling consumer lag draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingConsumerLagDraft:
    """A rolling consumer lag draft. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    bytes_scanned: int
    sequence: int
    dataset_id: str
    sample_rate: float
    capacity: int
    column: str
    segment: str
    status: RollingConsumerLagDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsumerLagDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingConsumerLagDraftStatus) -> bool:
        match self.status:
            case RollingConsumerLagDraftStatus.OPEN:
                return next_ == RollingConsumerLagDraftStatus.ARCHIVED
            case RollingConsumerLagDraftStatus.IN_REVIEW:
                return next_ == RollingConsumerLagDraftStatus.ARCHIVED
            case RollingConsumerLagDraftStatus.RESOLVED:
                return next_ == RollingConsumerLagDraftStatus.REOPENED
            case RollingConsumerLagDraftStatus.REOPENED:
                match next_:
                    case RollingConsumerLagDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsumerLagDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consumer lag draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(float(self.bytes_scanned) * float(self.sequence), 2)

    def copy(self) -> RollingConsumerLagDraft:
        return RollingConsumerLagDraft(
            code=self.code,
            name=self.name,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            column=self.column,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_consumer_lag_draft(code: str, name: str) -> RollingConsumerLagDraft:
    """Starts a rolling consumer lag draft in status open."""
    return RollingConsumerLagDraft(
        code=code,
        name=name,
        priority=0,
        bytes_scanned=0,
        sequence=0,
        dataset_id="",
        sample_rate=0.0,
        capacity=0,
        column="",
        segment="",
        status=RollingConsumerLagDraftStatus.OPEN,
    )


class RollingConsumerLagDraftRule(Protocol):
    """A rule a rolling consumer lag draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsumerLagDraft) -> list[str]: ...


@dataclass
class RollingConsumerLagDraftAllowedColumnRule:
    allowed: list[str]

    def check(self, item: RollingConsumerLagDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is not allowed"]
        return []


@dataclass
class RollingConsumerLagDraftRequiredColumnRule:
    message: str

    def check(self, item: RollingConsumerLagDraft) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagDraftRequiredCodeRule:
    message: str

    def check(self, item: RollingConsumerLagDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagDraftNameLengthRule:
    max_length: int

    def check(self, item: RollingConsumerLagDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsumerLagDraftSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RollingConsumerLagDraft) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConsumerLagDraftValidator:
    """Runs every rule of a rolling consumer lag draft."""

    rules: list[RollingConsumerLagDraftRule]

    def validate(self, item: RollingConsumerLagDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingConsumerLagDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsumerLagDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consumer_lag_draft_validator() -> RollingConsumerLagDraftValidator:
    return RollingConsumerLagDraftValidator(
        rules=[RollingConsumerLagDraftAllowedColumnRule(allowed=[]), RollingConsumerLagDraftRequiredColumnRule(message="rolling consumer lag draft needs a value"), RollingConsumerLagDraftRequiredCodeRule(message="rolling consumer lag draft needs a value"), RollingConsumerLagDraftNameLengthRule(max_length=86400), RollingConsumerLagDraftSequenceRangeRule(min=80, max=86400)],
    )


class RollingConsumerLagDraftStore(Protocol):
    """Keeps rolling consumer lag drafts by code."""

    def find(self, code: str) -> RollingConsumerLagDraft | None: ...

    def save(self, item: RollingConsumerLagDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsumerLagDraft]: ...


@dataclass
class MemoryRollingConsumerLagDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsumerLagDraft]
    order: list[str]

    def find(self, code: str) -> RollingConsumerLagDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsumerLagDraft) -> None:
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

    def list(self) -> list[RollingConsumerLagDraft]:
        out: list[RollingConsumerLagDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consumer_lag_draft_store() -> RollingConsumerLagDraftStore:
    return MemoryRollingConsumerLagDraftStore(items={}, order=[])


@dataclass
class CachedRollingConsumerLagDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsumerLagDraftStore
    entries: dict[str, RollingConsumerLagDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsumerLagDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsumerLagDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsumerLagDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsumerLagDraft]:
        return self.inner.list()


def new_cached_rolling_consumer_lag_draft_store(
    inner: MemoryRollingConsumerLagDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingConsumerLagDraftStore:
    return CachedRollingConsumerLagDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsumerLagDraftQuery:
    """Selects rolling consumer lag drafts. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsumerLagDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsumerLagDraft]) -> list[RollingConsumerLagDraft]:
        matched: list[RollingConsumerLagDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consumer_lag_drafts(
    store: RollingConsumerLagDraftStore,
    query: RollingConsumerLagDraftQuery,
) -> list[RollingConsumerLagDraft]:
    return query.apply(store.list())


class RollingConsumerLagDraftAdjuster(Protocol):
    """One step of the rolling consumer lag draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConsumerLagDraft, value: float) -> float: ...


@dataclass
class RoundingRollingConsumerLagDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingConsumerLagDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentRollingConsumerLagDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollingConsumerLagDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingConsumerLagDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingConsumerLagDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingConsumerLagDraftEngine:
    """Runs the rolling consumer lag draft steps in order and keeps a trace of each."""

    steps: list[RollingConsumerLagDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingConsumerLagDraft) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingConsumerLagDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_consumer_lag_draft_engine() -> RollingConsumerLagDraftEngine:
    return RollingConsumerLagDraftEngine(
        steps=[RoundingRollingConsumerLagDraftAdjuster(step=0.05), SegmentRollingConsumerLagDraftAdjuster(factors={"west": 0.93, "central": 1.21, "retail": 0.83}), CapRollingConsumerLagDraftAdjuster(cap=18111.0)],
        trace=[],
        floor=1.0,
        ceiling=59790.3,
    )


@dataclass
class RollingConsumerLagDraftReport:
    """Totals of rolling consumer lag drafts by segment."""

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


def build_rolling_consumer_lag_draft_report(
    title: str,
    items: list[RollingConsumerLagDraft],
    clock: Clock,
) -> RollingConsumerLagDraftReport:
    groups: dict[str, list[RollingConsumerLagDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingConsumerLagDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return RollingConsumerLagDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_consumer_lag_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_consumer_lag_draft(score: float) -> str:
    """Names the band a rolling consumer lag draft score falls in."""
    if score < 46.2:
        return "high"
    if score < 52.1:
        return "minimal"
    if score < 85.9:
        return "low"
    if score < 99.0:
        return "ok"
    return "watch"


def merge_rolling_consumer_lag_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_consumer_lag_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_rolling_consumer_lag_proposals_for_draft(items: list[RollingConsumerLagProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_rolling_consumer_lag_drafts_from_proposal(
    items: list[RollingConsumerLagProposal],
) -> list[RollingConsumerLagDraft]:
    out: list[RollingConsumerLagDraft] = []
    for item in items:
        derived = new_rolling_consumer_lag_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_rolling_consumer_lag_draft(item: RollingConsumerLagDraft) -> str:
    return normalize_seasonal_consumer_lag_manifest_code(item.code)
