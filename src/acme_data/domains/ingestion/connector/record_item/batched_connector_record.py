"""Batched connector records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedConnectorRecordStatus(StrEnum):
    """Where a batched connector record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedConnectorRecord:
    """One batched connector record, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    visible: bool
    segment: str
    threshold: float
    status: BatchedConnectorRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedConnectorRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedConnectorRecordStatus) -> bool:
        match self.status:
            case BatchedConnectorRecordStatus.PROPOSED:
                match next_:
                    case BatchedConnectorRecordStatus.REJECTED | BatchedConnectorRecordStatus.WITHDRAWN:
                        return True
                return False
            case BatchedConnectorRecordStatus.APPROVED:
                return next_ == BatchedConnectorRecordStatus.REJECTED or next_ == BatchedConnectorRecordStatus.WITHDRAWN
            case BatchedConnectorRecordStatus.REJECTED:
                match next_:
                    case BatchedConnectorRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedConnectorRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched connector record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> BatchedConnectorRecord:
        return BatchedConnectorRecord(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            visible=self.visible,
            segment=self.segment,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_connector_record(code: str, label: str) -> BatchedConnectorRecord:
    """Starts a batched connector record in status proposed."""
    return BatchedConnectorRecord(
        code=code,
        label=label,
        owner_id="",
        visible=False,
        segment="",
        threshold=0.0,
        status=BatchedConnectorRecordStatus.PROPOSED,
    )


class BatchedConnectorRecordRule(Protocol):
    """A rule a batched connector record must pass. Check returns its problems, or none."""

    def check(self, item: BatchedConnectorRecord) -> list[str]: ...


@dataclass
class BatchedConnectorRecordAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: BatchedConnectorRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is blocked"]
        return []


@dataclass
class BatchedConnectorRecordRequiredCodeRule:
    message: str

    def check(self, item: BatchedConnectorRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConnectorRecordRequiredLabelRule:
    message: str

    def check(self, item: BatchedConnectorRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConnectorRecordSegmentLengthRule:
    max_length: int

    def check(self, item: BatchedConnectorRecord) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConnectorRecordCodePrefixRule:
    prefix: str

    def check(self, item: BatchedConnectorRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedConnectorRecordVisibleGuardRule:
    limit: float

    def check(self, item: BatchedConnectorRecord) -> list[str]:
        if item.visible and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while visible"]
        return []


@dataclass
class BatchedConnectorRecordValidator:
    """Runs every rule of a batched connector record."""

    rules: list[BatchedConnectorRecordRule]

    def validate(self, item: BatchedConnectorRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedConnectorRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedConnectorRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_connector_record_validator() -> BatchedConnectorRecordValidator:
    return BatchedConnectorRecordValidator(
        rules=[BatchedConnectorRecordAllowedSegmentRule(allowed=["rolling", "legacy", "fallback"]), BatchedConnectorRecordRequiredCodeRule(message="batched connector record needs this field"), BatchedConnectorRecordRequiredLabelRule(message="batched connector record needs a value"), BatchedConnectorRecordSegmentLengthRule(max_length=16), BatchedConnectorRecordCodePrefixRule(prefix="Q"), BatchedConnectorRecordVisibleGuardRule(limit=9.7)],
    )


class BatchedConnectorRecordStore(Protocol):
    """Keeps batched connector records by code."""

    def find(self, code: str) -> BatchedConnectorRecord | None: ...

    def save(self, item: BatchedConnectorRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedConnectorRecord]: ...


@dataclass
class MemoryBatchedConnectorRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedConnectorRecord]
    order: list[str]

    def find(self, code: str) -> BatchedConnectorRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedConnectorRecord) -> None:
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

    def list(self) -> list[BatchedConnectorRecord]:
        out: list[BatchedConnectorRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_connector_record_store() -> BatchedConnectorRecordStore:
    return MemoryBatchedConnectorRecordStore(items={}, order=[])


@dataclass
class CachedBatchedConnectorRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedConnectorRecordStore
    entries: dict[str, BatchedConnectorRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedConnectorRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedConnectorRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedConnectorRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedConnectorRecord]:
        return self.inner.list()


def new_cached_batched_connector_record_store(
    inner: MemoryBatchedConnectorRecordStore,
    ttl: int,
    clock: Clock,
) -> BatchedConnectorRecordStore:
    return CachedBatchedConnectorRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedConnectorRecordQuery:
    """Selects batched connector records. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedConnectorRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedConnectorRecord]) -> list[BatchedConnectorRecord]:
        matched: list[BatchedConnectorRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_connector_records(
    store: BatchedConnectorRecordStore,
    query: BatchedConnectorRecordQuery,
) -> list[BatchedConnectorRecord]:
    return query.apply(store.list())


class BatchedConnectorRecordAdjuster(Protocol):
    """One step of the batched connector record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedConnectorRecord, value: float) -> float: ...


@dataclass
class TieredBatchedConnectorRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedConnectorRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedConnectorRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedConnectorRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedConnectorRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedConnectorRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedConnectorRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedConnectorRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedConnectorRecordEngine:
    """Runs the batched connector record steps in order and keeps a trace of each."""

    steps: list[BatchedConnectorRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedConnectorRecord) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedConnectorRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_connector_record_engine(flags: Registry) -> BatchedConnectorRecordEngine:
    return BatchedConnectorRecordEngine(
        steps=[TieredBatchedConnectorRecordAdjuster(bounds=[131.0, 809.0, 9639.0], rates=[1.19, 0.88, 1.04]), MinimumBatchedConnectorRecordAdjuster(minimum=2.7), FlaggedBatchedConnectorRecordAdjuster(flags=flags, flag="batched-connector-record-default", percent=-7.2), RoundingBatchedConnectorRecordAdjuster(step=0.25)],
        trace=[],
        floor=2.0,
        ceiling=16070.6,
    )


@dataclass
class BatchedConnectorRecordView:
    """How screens and exports show a batched connector record."""

    code: str
    label_text: str
    owner_id: str
    visible: str
    segment_text: str
    threshold: str
    status_label: str


def to_batched_connector_record_view(item: BatchedConnectorRecord) -> BatchedConnectorRecordView:
    return BatchedConnectorRecordView(
        code=item.code,
        label_text=item.label,
        owner_id=item.owner_id,
        visible=f"{item.visible}",
        segment_text=item.segment,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_connector_record_views(items: list[BatchedConnectorRecord]) -> list[BatchedConnectorRecordView]:
    views: list[BatchedConnectorRecordView] = []
    for item in items:
        views.append(to_batched_connector_record_view(item))
    return views


def sum_batched_connector_record_view(view: BatchedConnectorRecordView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class BatchedConnectorRecordReport:
    """Totals of batched connector records by segment."""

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


def build_batched_connector_record_report(
    title: str,
    items: list[BatchedConnectorRecord],
    clock: Clock,
) -> BatchedConnectorRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedConnectorRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedConnectorRecordWorkflow:
    """Moves batched connector records through their life cycle and keeps a journal of what it did."""

    store: BatchedConnectorRecordStore
    validator: BatchedConnectorRecordValidator
    clock: Clock
    journal: list[str]
    engine: BatchedConnectorRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched connector record {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedConnectorRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched connector record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedConnectorRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched connector record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_batched_connector_record_workflow(
    store: BatchedConnectorRecordStore,
    clock: Clock,
    flags: Registry,
) -> BatchedConnectorRecordWorkflow:
    return BatchedConnectorRecordWorkflow(
        store=store,
        validator=default_batched_connector_record_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_connector_record_engine(flags),
    )


def batched_connector_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_batched_connector_record(score: float) -> str:
    """Names the band a batched connector record score falls in."""
    if score < 21.6:
        return "medium"
    if score < 74.7:
        return "high"
    if score < 88.2:
        return "critical"
    if score < 98.7:
        return "minimal"
    return "watch"


def probe_batched_connector_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-connector-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
