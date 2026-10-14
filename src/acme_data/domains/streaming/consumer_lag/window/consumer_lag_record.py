"""Consumer lag records: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagRecordStatus(StrEnum):
    """Where a consumer lag record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsumerLagRecord:
    """A consumer lag record as the consumer lag team keeps it."""

    code: str
    title: str
    row_count: int
    sample_rate: float
    column: str
    expires_at: int
    status: ConsumerLagRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagRecordStatus) -> bool:
        match self.status:
            case ConsumerLagRecordStatus.IDLE:
                match next_:
                    case ConsumerLagRecordStatus.DRAINING:
                        return True
                return False
            case ConsumerLagRecordStatus.WARMING:
                match next_:
                    case ConsumerLagRecordStatus.READY:
                        return True
                return False
            case ConsumerLagRecordStatus.READY:
                match next_:
                    case ConsumerLagRecordStatus.STOPPED:
                        return True
                return False
            case ConsumerLagRecordStatus.DRAINING:
                match next_:
                    case ConsumerLagRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'consumer lag record'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) - self.sample_rate, 2)

    def copy(self) -> ConsumerLagRecord:
        return ConsumerLagRecord(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            sample_rate=self.sample_rate,
            column=self.column,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_record(code: str, title: str) -> ConsumerLagRecord:
    """Starts a consumer lag record in status idle."""
    return ConsumerLagRecord(
        code=code,
        title=title,
        row_count=0,
        sample_rate=0.0,
        column="",
        expires_at=0,
        status=ConsumerLagRecordStatus.IDLE,
    )


class ConsumerLagRecordRule(Protocol):
    """A rule a consumer lag record must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagRecord) -> list[str]: ...


@dataclass
class ConsumerLagRecordCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagRecordRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagRecordAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ConsumerLagRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ConsumerLagRecordTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagRecordColumnLengthRule:
    max_length: int

    def check(self, item: ConsumerLagRecord) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagRecordValidator:
    """Runs every rule of a consumer lag record."""

    rules: list[ConsumerLagRecordRule]

    def validate(self, item: ConsumerLagRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_record_validator() -> ConsumerLagRecordValidator:
    return ConsumerLagRecordValidator(
        rules=[ConsumerLagRecordCodePrefixRule(prefix="Q"), ConsumerLagRecordRequiredTitleRule(message="consumer lag record needs a value"), ConsumerLagRecordAllowedTitleRule(allowed=["legacy", "primary"]), ConsumerLagRecordTitleLengthRule(max_length=64), ConsumerLagRecordColumnLengthRule(max_length=16)],
    )


class ConsumerLagRecordStore(Protocol):
    """Keeps consumer lag records by code."""

    def find(self, code: str) -> ConsumerLagRecord | None: ...

    def save(self, item: ConsumerLagRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagRecord]: ...


@dataclass
class MemoryConsumerLagRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagRecord]
    order: list[str]

    def find(self, code: str) -> ConsumerLagRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagRecord) -> None:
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

    def list(self) -> list[ConsumerLagRecord]:
        out: list[ConsumerLagRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_record_store() -> ConsumerLagRecordStore:
    return MemoryConsumerLagRecordStore(items={}, order=[])


@dataclass
class CachedConsumerLagRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagRecordStore
    entries: dict[str, ConsumerLagRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagRecord]:
        return self.inner.list()


def new_cached_consumer_lag_record_store(
    inner: MemoryConsumerLagRecordStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagRecordStore:
    return CachedConsumerLagRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagRecordQuery:
    """Selects consumer lag records. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagRecord]) -> list[ConsumerLagRecord]:
        matched: list[ConsumerLagRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_records(
    store: ConsumerLagRecordStore,
    query: ConsumerLagRecordQuery,
) -> list[ConsumerLagRecord]:
    return query.apply(store.list())


class ConsumerLagRecordModifier(Protocol):
    """One step of the consumer lag record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagRecord, value: float) -> float: ...


@dataclass
class ConsumerLagRecordSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ConsumerLagRecord, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentConsumerLagRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsumerLagRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapConsumerLagRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConsumerLagRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedConsumerLagRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagRecordEngine:
    """Runs the consumer lag record steps in order and keeps a trace of each."""

    steps: list[ConsumerLagRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsumerLagRecord) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ConsumerLagRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consumer_lag_record_engine(flags: Registry) -> ConsumerLagRecordEngine:
    return ConsumerLagRecordEngine(
        steps=[ConsumerLagRecordSampleRateOffsetAdjuster(weight=0.99), PercentConsumerLagRecordAdjuster(percent=-14.4), RoundingConsumerLagRecordAdjuster(step=0.05), CapConsumerLagRecordAdjuster(cap=41297.0), TieredConsumerLagRecordAdjuster(bounds=[182.0, 3255.0], rates=[1.08, 0.91]), FlaggedConsumerLagRecordAdjuster(flags=flags, flag="consumer-lag-record-pending", percent=5.7)],
        trace=[],
        floor=1.2,
        ceiling=86654.7,
    )


@dataclass
class ConsumerLagRecordView:
    """How screens and exports show a consumer lag record."""

    code: str
    title: str
    row_count_text: str
    sample_rate: str
    column: str
    expires_at_text: str
    status_label: str


def to_consumer_lag_record_view(item: ConsumerLagRecord) -> ConsumerLagRecordView:
    return ConsumerLagRecordView(
        code=item.code,
        title=truncate(item.title, 120),
        row_count_text=str(item.row_count),
        sample_rate=format(item.sample_rate, ".2f"),
        column=item.column,
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_record_views(items: list[ConsumerLagRecord]) -> list[ConsumerLagRecordView]:
    views: list[ConsumerLagRecordView] = []
    for item in items:
        views.append(to_consumer_lag_record_view(item))
    return views


def sum_consumer_lag_record_view(view: ConsumerLagRecordView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_row_count) + parsed_sample_rate + float(parsed_expires_at)


@dataclass
class ConsumerLagRecordReport:
    """Totals of consumer lag records by title."""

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


def build_consumer_lag_record_report(
    title: str,
    items: list[ConsumerLagRecord],
    clock: Clock,
) -> ConsumerLagRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagRecordService:
    """Moves consumer lag records through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagRecordStore
    validator: ConsumerLagRecordValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_consumer_lag_record_service(
    store: ConsumerLagRecordStore,
    clock: Clock,
    flags: Registry,
) -> ConsumerLagRecordService:
    return ConsumerLagRecordService(
        store=store,
        validator=default_consumer_lag_record_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_record_engine(flags),
    )


def classify_consumer_lag_record(score: float) -> str:
    """Names the band a consumer lag record score falls in."""
    if score < 27.5:
        return "medium"
    if score < 74.2:
        return "elevated"
    if score < 79.6:
        return "critical"
    return "ok"


def consumer_lag_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_consumer_lag_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_consumer_lag_record_code(code: str) -> str:
    """Puts a consumer lag record code in its canonical CLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLR-"):
        return clean
    return f"CLR-{clean.replace(' ', '-')}"
