"""Seasonal snapshot mappings: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalSnapshotMappingStatus(StrEnum):
    """Where a seasonal snapshot mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalSnapshotMapping:
    """The record of a seasonal snapshot mapping and its current status."""

    code: str
    label: str
    tags: list[str]
    maximum: float
    timezone: str
    job_id: str
    status: SeasonalSnapshotMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotMappingStatus) -> bool:
        match self.status:
            case SeasonalSnapshotMappingStatus.NEW:
                match next_:
                    case SeasonalSnapshotMappingStatus.DONE | SeasonalSnapshotMappingStatus.FAILED:
                        return True
                return False
            case SeasonalSnapshotMappingStatus.QUEUED:
                return next_ == SeasonalSnapshotMappingStatus.RUNNING or next_ == SeasonalSnapshotMappingStatus.FAILED
            case SeasonalSnapshotMappingStatus.RUNNING:
                match next_:
                    case SeasonalSnapshotMappingStatus.DONE | SeasonalSnapshotMappingStatus.FAILED:
                        return True
                return False
            case SeasonalSnapshotMappingStatus.DONE:
                match next_:
                    case SeasonalSnapshotMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSnapshotMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> SeasonalSnapshotMapping:
        return SeasonalSnapshotMapping(
            code=self.code,
            label=self.label,
            tags=self.tags,
            maximum=self.maximum,
            timezone=self.timezone,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_snapshot_mapping(code: str, label: str) -> SeasonalSnapshotMapping:
    """Starts a seasonal snapshot mapping in status new."""
    return SeasonalSnapshotMapping(
        code=code,
        label=label,
        tags=[],
        maximum=0.0,
        timezone="",
        job_id="",
        status=SeasonalSnapshotMappingStatus.NEW,
    )


class SeasonalSnapshotMappingRule(Protocol):
    """A rule a seasonal snapshot mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSnapshotMapping) -> list[str]: ...


@dataclass
class SeasonalSnapshotMappingLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalSnapshotMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSnapshotMappingRequiredJobIdRule:
    message: str

    def check(self, item: SeasonalSnapshotMapping) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotMappingRequiredLabelRule:
    message: str

    def check(self, item: SeasonalSnapshotMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotMappingRequiredTimezoneRule:
    message: str

    def check(self, item: SeasonalSnapshotMapping) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSnapshotMappingValidator:
    """Runs every rule of a seasonal snapshot mapping."""

    rules: list[SeasonalSnapshotMappingRule]

    def validate(self, item: SeasonalSnapshotMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalSnapshotMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSnapshotMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_snapshot_mapping_validator() -> SeasonalSnapshotMappingValidator:
    return SeasonalSnapshotMappingValidator(
        rules=[SeasonalSnapshotMappingLabelLengthRule(max_length=86400), SeasonalSnapshotMappingRequiredJobIdRule(message="seasonal snapshot mapping needs this field"), SeasonalSnapshotMappingRequiredLabelRule(message="seasonal snapshot mapping needs an entry"), SeasonalSnapshotMappingRequiredTimezoneRule(message="seasonal snapshot mapping needs this field")],
    )


class SeasonalSnapshotMappingStore(Protocol):
    """Keeps seasonal snapshot mappings by code."""

    def find(self, code: str) -> SeasonalSnapshotMapping | None: ...

    def save(self, item: SeasonalSnapshotMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotMapping]: ...


@dataclass
class MemorySeasonalSnapshotMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotMapping) -> None:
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

    def list(self) -> list[SeasonalSnapshotMapping]:
        out: list[SeasonalSnapshotMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_mapping_store() -> SeasonalSnapshotMappingStore:
    return MemorySeasonalSnapshotMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotMappingStore
    entries: dict[str, SeasonalSnapshotMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotMapping]:
        return self.inner.list()


def new_cached_seasonal_snapshot_mapping_store(
    inner: MemorySeasonalSnapshotMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotMappingStore:
    return CachedSeasonalSnapshotMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotMappingQuery:
    """Selects seasonal snapshot mappings. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotMapping]) -> list[SeasonalSnapshotMapping]:
        matched: list[SeasonalSnapshotMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_mappings(
    store: SeasonalSnapshotMappingStore,
    query: SeasonalSnapshotMappingQuery,
) -> list[SeasonalSnapshotMapping]:
    return query.apply(store.list())


@dataclass
class SeasonalSnapshotMappingReport:
    """Totals of seasonal snapshot mappings by label."""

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


def build_seasonal_snapshot_mapping_report(
    title: str,
    items: list[SeasonalSnapshotMapping],
    clock: Clock,
) -> SeasonalSnapshotMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalSnapshotMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_snapshot_mapping_code(code: str) -> str:
    """Puts a seasonal snapshot mapping code in its canonical SSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSM-"):
        return clean
    return f"SSM-{clean.replace(' ', '-')}"


def merge_seasonal_snapshot_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
