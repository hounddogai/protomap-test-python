"""Scheduled backfill records: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.manifests.cursor_manifest import cursor_manifest_bucket
from acme_data.domains.ingestion.cursor.manifests.scheduled_cursor_forecast import ScheduledCursorForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledBackfillRecordStatus(StrEnum):
    """Where a scheduled backfill record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledBackfillRecord:
    """A scheduled backfill record. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    retries: int
    version: int
    status: ScheduledBackfillRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBackfillRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledBackfillRecordStatus) -> bool:
        match self.status:
            case ScheduledBackfillRecordStatus.OPEN:
                match next_:
                    case ScheduledBackfillRecordStatus.IN_REVIEW:
                        return True
                return False
            case ScheduledBackfillRecordStatus.IN_REVIEW:
                match next_:
                    case ScheduledBackfillRecordStatus.REOPENED | ScheduledBackfillRecordStatus.ARCHIVED:
                        return True
                return False
            case ScheduledBackfillRecordStatus.RESOLVED:
                match next_:
                    case ScheduledBackfillRecordStatus.ARCHIVED:
                        return True
                return False
            case ScheduledBackfillRecordStatus.REOPENED:
                match next_:
                    case ScheduledBackfillRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledBackfillRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled backfill record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(float(self.version) + float(self.retries), 2)

    def copy(self) -> ScheduledBackfillRecord:
        return ScheduledBackfillRecord(
            code=self.code,
            label=self.label,
            description=self.description,
            retries=self.retries,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_backfill_record(code: str, label: str) -> ScheduledBackfillRecord:
    """Starts a scheduled backfill record in status open."""
    return ScheduledBackfillRecord(
        code=code,
        label=label,
        description="",
        retries=0,
        version=0,
        status=ScheduledBackfillRecordStatus.OPEN,
    )


class ScheduledBackfillRecordRule(Protocol):
    """A rule a scheduled backfill record must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBackfillRecord) -> list[str]: ...


@dataclass
class ScheduledBackfillRecordDescriptionLengthRule:
    max_length: int

    def check(self, item: ScheduledBackfillRecord) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBackfillRecordLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledBackfillRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBackfillRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledBackfillRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ScheduledBackfillRecordValidator:
    """Runs every rule of a scheduled backfill record."""

    rules: list[ScheduledBackfillRecordRule]

    def validate(self, item: ScheduledBackfillRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledBackfillRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBackfillRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_backfill_record_validator() -> ScheduledBackfillRecordValidator:
    return ScheduledBackfillRecordValidator(
        rules=[ScheduledBackfillRecordDescriptionLengthRule(max_length=16), ScheduledBackfillRecordLabelLengthRule(max_length=255), ScheduledBackfillRecordAllowedCodeRule(allowed=["capped", "strict", "manual"])],
    )


class ScheduledBackfillRecordStore(Protocol):
    """Keeps scheduled backfill records by code."""

    def find(self, code: str) -> ScheduledBackfillRecord | None: ...

    def save(self, item: ScheduledBackfillRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBackfillRecord]: ...


@dataclass
class MemoryScheduledBackfillRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBackfillRecord]
    order: list[str]

    def find(self, code: str) -> ScheduledBackfillRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBackfillRecord) -> None:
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

    def list(self) -> list[ScheduledBackfillRecord]:
        out: list[ScheduledBackfillRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_backfill_record_store() -> ScheduledBackfillRecordStore:
    return MemoryScheduledBackfillRecordStore(items={}, order=[])


@dataclass
class CachedScheduledBackfillRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBackfillRecordStore
    entries: dict[str, ScheduledBackfillRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBackfillRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBackfillRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBackfillRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBackfillRecord]:
        return self.inner.list()


def new_cached_scheduled_backfill_record_store(
    inner: MemoryScheduledBackfillRecordStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBackfillRecordStore:
    return CachedScheduledBackfillRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBackfillRecordQuery:
    """Selects scheduled backfill records. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBackfillRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBackfillRecord]) -> list[ScheduledBackfillRecord]:
        matched: list[ScheduledBackfillRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_backfill_records(
    store: ScheduledBackfillRecordStore,
    query: ScheduledBackfillRecordQuery,
) -> list[ScheduledBackfillRecord]:
    return query.apply(store.list())


class ScheduledBackfillRecordModifier(Protocol):
    """One step of the scheduled backfill record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float: ...


@dataclass
class MinimumScheduledBackfillRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelScheduledBackfillRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledBackfillRecordRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentScheduledBackfillRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledBackfillRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledBackfillRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledBackfillRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledBackfillRecordEngine:
    """Runs the scheduled backfill record steps in order and keeps a trace of each."""

    steps: list[ScheduledBackfillRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledBackfillRecord) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ScheduledBackfillRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_backfill_record_engine() -> ScheduledBackfillRecordEngine:
    return ScheduledBackfillRecordEngine(
        steps=[MinimumScheduledBackfillRecordAdjuster(minimum=23.7), LabelScheduledBackfillRecordAdjuster(factors={"online": 0.71, "central": 1.36}), ScheduledBackfillRecordRetriesOffsetAdjuster(weight=0.89), PercentScheduledBackfillRecordAdjuster(percent=23.7), TieredScheduledBackfillRecordAdjuster(bounds=[6617.0, 8122.0, 9522.0], rates=[1.13, 0.87, 1.08]), RoundingScheduledBackfillRecordAdjuster(step=0.25)],
        trace=[],
        floor=1.5,
        ceiling=56275.0,
    )


@dataclass
class ScheduledBackfillRecordReport:
    """Totals of scheduled backfill records by label."""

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


def build_scheduled_backfill_record_report(
    title: str,
    items: list[ScheduledBackfillRecord],
    clock: Clock,
) -> ScheduledBackfillRecordReport:
    groups: dict[str, list[ScheduledBackfillRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledBackfillRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ScheduledBackfillRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_backfill_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_backfill_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_scheduled_backfill_record_code(code: str) -> str:
    """Puts a scheduled backfill record code in its canonical SBR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBR-"):
        return clean
    return f"SBR-{clean.replace(' ', '-')}"


def summarize_scheduled_cursor_forecasts_for_record(items: list[ScheduledCursorForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_scheduled_backfill_records_from_forecast(
    items: list[ScheduledCursorForecast],
) -> list[ScheduledBackfillRecord]:
    out: list[ScheduledBackfillRecord] = []
    for item in items:
        derived = new_scheduled_backfill_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_scheduled_backfill_record(item: ScheduledBackfillRecord) -> str:
    return cursor_manifest_bucket(item.net_exposure())
