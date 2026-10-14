"""Weighted mapping records: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.exception.pending_backfill_summary import PendingBackfillSummary
from acme_data.domains.ingestion.backfill.exception.rolling_backfill_exception import (
    normalize_rolling_backfill_exception_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedMappingRecordStatus(StrEnum):
    """Where a weighted mapping record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedMappingRecord:
    """One weighted mapping record, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    ceiling: float
    duration_minutes: int
    dataset_id: str
    country: str
    revision: int
    attempts: int
    phone: str
    description: str
    status: WeightedMappingRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMappingRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedMappingRecordStatus) -> bool:
        match self.status:
            case WeightedMappingRecordStatus.OPEN:
                return next_ == WeightedMappingRecordStatus.IN_REVIEW or next_ == WeightedMappingRecordStatus.ARCHIVED
            case WeightedMappingRecordStatus.IN_REVIEW:
                match next_:
                    case WeightedMappingRecordStatus.ARCHIVED:
                        return True
                return False
            case WeightedMappingRecordStatus.RESOLVED:
                return next_ == WeightedMappingRecordStatus.ARCHIVED
            case WeightedMappingRecordStatus.REOPENED:
                match next_:
                    case WeightedMappingRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedMappingRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted mapping record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.ceiling + float(self.attempts), 2)

    def copy(self) -> WeightedMappingRecord:
        return WeightedMappingRecord(
            code=self.code,
            title=self.title,
            currency=self.currency,
            ceiling=self.ceiling,
            duration_minutes=self.duration_minutes,
            dataset_id=self.dataset_id,
            country=self.country,
            revision=self.revision,
            attempts=self.attempts,
            phone=self.phone,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_mapping_record(code: str, title: str) -> WeightedMappingRecord:
    """Starts a weighted mapping record in status open."""
    return WeightedMappingRecord(
        code=code,
        title=title,
        currency="",
        ceiling=0.0,
        duration_minutes=0,
        dataset_id="",
        country="",
        revision=0,
        attempts=0,
        phone="",
        description="",
        status=WeightedMappingRecordStatus.OPEN,
    )


class WeightedMappingRecordRule(Protocol):
    """A rule a weighted mapping record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMappingRecord) -> list[str]: ...


@dataclass
class WeightedMappingRecordDatasetIdLengthRule:
    max_length: int

    def check(self, item: WeightedMappingRecord) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMappingRecordRequiredCurrencyRule:
    message: str

    def check(self, item: WeightedMappingRecord) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMappingRecordCodeLengthRule:
    max_length: int

    def check(self, item: WeightedMappingRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMappingRecordCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedMappingRecord) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedMappingRecordRequiredDatasetIdRule:
    message: str

    def check(self, item: WeightedMappingRecord) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMappingRecordRevisionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedMappingRecord) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class WeightedMappingRecordValidator:
    """Runs every rule of a weighted mapping record."""

    rules: list[WeightedMappingRecordRule]

    def validate(self, item: WeightedMappingRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedMappingRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMappingRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_mapping_record_validator() -> WeightedMappingRecordValidator:
    return WeightedMappingRecordValidator(
        rules=[WeightedMappingRecordDatasetIdLengthRule(max_length=86400), WeightedMappingRecordRequiredCurrencyRule(message="weighted mapping record needs a value"), WeightedMappingRecordCodeLengthRule(max_length=32), WeightedMappingRecordCeilingRangeRule(min=6.8, max=2329.6), WeightedMappingRecordRequiredDatasetIdRule(message="weighted mapping record needs an entry"), WeightedMappingRecordRevisionRangeRule(min=64, max=120)],
    )


class WeightedMappingRecordStore(Protocol):
    """Keeps weighted mapping records by code."""

    def find(self, code: str) -> WeightedMappingRecord | None: ...

    def save(self, item: WeightedMappingRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMappingRecord]: ...


@dataclass
class MemoryWeightedMappingRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMappingRecord]
    order: list[str]

    def find(self, code: str) -> WeightedMappingRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMappingRecord) -> None:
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

    def list(self) -> list[WeightedMappingRecord]:
        out: list[WeightedMappingRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_mapping_record_store() -> WeightedMappingRecordStore:
    return MemoryWeightedMappingRecordStore(items={}, order=[])


@dataclass
class CachedWeightedMappingRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMappingRecordStore
    entries: dict[str, WeightedMappingRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMappingRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMappingRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMappingRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMappingRecord]:
        return self.inner.list()


def new_cached_weighted_mapping_record_store(
    inner: MemoryWeightedMappingRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedMappingRecordStore:
    return CachedWeightedMappingRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMappingRecordQuery:
    """Selects weighted mapping records. Empty fields match all."""

    country: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMappingRecord) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMappingRecord]) -> list[WeightedMappingRecord]:
        matched: list[WeightedMappingRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_mapping_records(
    store: WeightedMappingRecordStore,
    query: WeightedMappingRecordQuery,
) -> list[WeightedMappingRecord]:
    return query.apply(store.list())


@dataclass
class WeightedMappingRecordView:
    """How screens and exports show a weighted mapping record."""

    code: str
    title_text: str
    currency: str
    ceiling_text: str
    duration_minutes: str
    dataset_id_text: str
    country_text: str
    revision: str
    attempts: str
    phone: str
    description: str
    status_label: str


def to_weighted_mapping_record_view(item: WeightedMappingRecord) -> WeightedMappingRecordView:
    return WeightedMappingRecordView(
        code=item.code,
        title_text=item.title,
        currency=truncate(item.currency, 64),
        ceiling_text=format(item.ceiling, ".2f"),
        duration_minutes=str(item.duration_minutes),
        dataset_id_text=truncate(item.dataset_id, 80),
        country_text=item.country,
        revision=str(item.revision),
        attempts=str(item.attempts),
        phone=item.phone,
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_mapping_record_views(items: list[WeightedMappingRecord]) -> list[WeightedMappingRecordView]:
    views: list[WeightedMappingRecordView] = []
    for item in items:
        views.append(to_weighted_mapping_record_view(item))
    return views


def sum_weighted_mapping_record_view(view: WeightedMappingRecordView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_revision = int(view.revision)
    return parsed_ceiling + float(parsed_duration_minutes) + float(parsed_revision)


@dataclass
class WeightedMappingRecordReport:
    """Totals of weighted mapping records by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_weighted_mapping_record_report(
    title: str,
    items: list[WeightedMappingRecord],
    clock: Clock,
) -> WeightedMappingRecordReport:
    groups: dict[str, list[WeightedMappingRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedMappingRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return WeightedMappingRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_mapping_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_mapping_record(score: float) -> str:
    """Names the band a weighted mapping record score falls in."""
    if score < 18.9:
        return "minimal"
    if score < 60.5:
        return "high"
    return "medium"


def probe_weighted_mapping_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-mapping-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_backfill_summaries_for_record(items: list[PendingBackfillSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_mapping_records_from_summary(
    items: list[PendingBackfillSummary],
) -> list[WeightedMappingRecord]:
    out: list[WeightedMappingRecord] = []
    for item in items:
        derived = new_weighted_mapping_record(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_weighted_mapping_record(item: WeightedMappingRecord) -> str:
    return normalize_rolling_backfill_exception_code(item.code)
