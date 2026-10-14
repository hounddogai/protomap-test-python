"""Export bundles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportBundleStatus(StrEnum):
    """Where a export bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportBundle:
    """The record of a export bundle and its current status."""

    code: str
    name: str
    threshold: float
    ends_at: int
    retries: int
    partition: str
    created_at: int
    maximum: float
    status: ExportBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportBundleStatus) -> bool:
        match self.status:
            case ExportBundleStatus.REQUESTED:
                match next_:
                    case ExportBundleStatus.GRANTED | ExportBundleStatus.EXPIRED:
                        return True
                return False
            case ExportBundleStatus.GRANTED:
                return next_ == ExportBundleStatus.REVOKED or next_ == ExportBundleStatus.EXPIRED
            case ExportBundleStatus.REVOKED:
                match next_:
                    case ExportBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.threshold - self.maximum, 2)

    def copy(self) -> ExportBundle:
        return ExportBundle(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            ends_at=self.ends_at,
            retries=self.retries,
            partition=self.partition,
            created_at=self.created_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_bundle(code: str, name: str) -> ExportBundle:
    """Starts a export bundle in status requested."""
    return ExportBundle(
        code=code,
        name=name,
        threshold=0.0,
        ends_at=0,
        retries=0,
        partition="",
        created_at=0,
        maximum=0.0,
        status=ExportBundleStatus.REQUESTED,
    )


class ExportBundleRule(Protocol):
    """A rule a export bundle must pass. Check returns its problems, or none."""

    def check(self, item: ExportBundle) -> list[str]: ...


@dataclass
class ExportBundleCodePrefixRule:
    prefix: str

    def check(self, item: ExportBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ExportBundle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportBundleNameLengthRule:
    max_length: int

    def check(self, item: ExportBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportBundleCodeLengthRule:
    max_length: int

    def check(self, item: ExportBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportBundleAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ExportBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is duplicated"]
        return []


@dataclass
class ExportBundleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportBundle) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ExportBundleValidator:
    """Runs every rule of a export bundle."""

    rules: list[ExportBundleRule]

    def validate(self, item: ExportBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_bundle_validator() -> ExportBundleValidator:
    return ExportBundleValidator(
        rules=[ExportBundleCodePrefixRule(prefix="ACM"), ExportBundleThresholdRangeRule(min=4.8, max=3604.2), ExportBundleNameLengthRule(max_length=255), ExportBundleCodeLengthRule(max_length=80), ExportBundleAllowedPartitionRule(allowed=["capped", "legacy", "capped"]), ExportBundleEndsAtRangeRule(min=16, max=32)],
    )


class ExportBundleStore(Protocol):
    """Keeps export bundles by code."""

    def find(self, code: str) -> ExportBundle | None: ...

    def save(self, item: ExportBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportBundle]: ...


@dataclass
class MemoryExportBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportBundle]
    order: list[str]

    def find(self, code: str) -> ExportBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportBundle) -> None:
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

    def list(self) -> list[ExportBundle]:
        out: list[ExportBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_bundle_store() -> ExportBundleStore:
    return MemoryExportBundleStore(items={}, order=[])


@dataclass
class CachedExportBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportBundleStore
    entries: dict[str, ExportBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportBundle]:
        return self.inner.list()


def new_cached_export_bundle_store(inner: MemoryExportBundleStore, ttl: int, clock: Clock) -> ExportBundleStore:
    return CachedExportBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportBundleQuery:
    """Selects export bundles. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportBundle]) -> list[ExportBundle]:
        matched: list[ExportBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_bundles(store: ExportBundleStore, query: ExportBundleQuery) -> list[ExportBundle]:
    return query.apply(store.list())


@dataclass
class ExportBundleView:
    """How screens and exports show a export bundle."""

    code_text: str
    name: str
    threshold: str
    ends_at: str
    retries: str
    partition_text: str
    created_at_text: str
    maximum_text: str
    status_label: str


def to_export_bundle_view(item: ExportBundle) -> ExportBundleView:
    return ExportBundleView(
        code_text=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        ends_at=str(item.ends_at),
        retries=str(item.retries),
        partition_text=truncate(item.partition, 64),
        created_at_text=str(item.created_at),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_bundle_views(items: list[ExportBundle]) -> list[ExportBundleView]:
    views: list[ExportBundleView] = []
    for item in items:
        views.append(to_export_bundle_view(item))
    return views


def sum_export_bundle_view(view: ExportBundleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_ends_at = int(view.ends_at)
    parsed_retries = int(view.retries)
    return parsed_threshold + float(parsed_ends_at) + float(parsed_retries)


@dataclass
class ExportBundleReport:
    """Totals of export bundles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_export_bundle_report(title: str, items: list[ExportBundle], clock: Clock) -> ExportBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExportBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_export_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def export_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
