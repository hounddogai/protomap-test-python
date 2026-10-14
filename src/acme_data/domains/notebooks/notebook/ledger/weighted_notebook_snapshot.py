"""Weighted notebook snapshots: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedNotebookSnapshotStatus(StrEnum):
    """Where a weighted notebook snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedNotebookSnapshot:
    """One weighted notebook snapshot, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    row_count: int
    partition: str
    version: int
    status: WeightedNotebookSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedNotebookSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedNotebookSnapshotStatus) -> bool:
        match self.status:
            case WeightedNotebookSnapshotStatus.CREATED:
                match next_:
                    case WeightedNotebookSnapshotStatus.PUBLISHED | WeightedNotebookSnapshotStatus.RETIRED:
                        return True
                return False
            case WeightedNotebookSnapshotStatus.VALIDATED:
                return next_ == WeightedNotebookSnapshotStatus.RETIRED
            case WeightedNotebookSnapshotStatus.PUBLISHED:
                match next_:
                    case WeightedNotebookSnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedNotebookSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted notebook snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'weighted notebook snapshot'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.version) + float(self.row_count), 2)

    def copy(self) -> WeightedNotebookSnapshot:
        return WeightedNotebookSnapshot(
            code=self.code,
            label=self.label,
            region=self.region,
            row_count=self.row_count,
            partition=self.partition,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_notebook_snapshot(code: str, label: str) -> WeightedNotebookSnapshot:
    """Starts a weighted notebook snapshot in status created."""
    return WeightedNotebookSnapshot(
        code=code,
        label=label,
        region="",
        row_count=0,
        partition="",
        version=0,
        status=WeightedNotebookSnapshotStatus.CREATED,
    )


class WeightedNotebookSnapshotRule(Protocol):
    """A rule a weighted notebook snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedNotebookSnapshot) -> list[str]: ...


@dataclass
class WeightedNotebookSnapshotRegionLengthRule:
    max_length: int

    def check(self, item: WeightedNotebookSnapshot) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedNotebookSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedNotebookSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class WeightedNotebookSnapshotVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedNotebookSnapshot) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedNotebookSnapshotValidator:
    """Runs every rule of a weighted notebook snapshot."""

    rules: list[WeightedNotebookSnapshotRule]

    def validate(self, item: WeightedNotebookSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedNotebookSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedNotebookSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_notebook_snapshot_validator() -> WeightedNotebookSnapshotValidator:
    return WeightedNotebookSnapshotValidator(
        rules=[WeightedNotebookSnapshotRegionLengthRule(max_length=3600), WeightedNotebookSnapshotAllowedCodeRule(allowed=[]), WeightedNotebookSnapshotVersionRangeRule(min=64, max=255)],
    )


class WeightedNotebookSnapshotStore(Protocol):
    """Keeps weighted notebook snapshots by code."""

    def find(self, code: str) -> WeightedNotebookSnapshot | None: ...

    def save(self, item: WeightedNotebookSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedNotebookSnapshot]: ...


@dataclass
class MemoryWeightedNotebookSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedNotebookSnapshot]
    order: list[str]

    def find(self, code: str) -> WeightedNotebookSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedNotebookSnapshot) -> None:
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

    def list(self) -> list[WeightedNotebookSnapshot]:
        out: list[WeightedNotebookSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_notebook_snapshot_store() -> WeightedNotebookSnapshotStore:
    return MemoryWeightedNotebookSnapshotStore(items={}, order=[])


@dataclass
class CachedWeightedNotebookSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedNotebookSnapshotStore
    entries: dict[str, WeightedNotebookSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedNotebookSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedNotebookSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedNotebookSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedNotebookSnapshot]:
        return self.inner.list()


def new_cached_weighted_notebook_snapshot_store(
    inner: MemoryWeightedNotebookSnapshotStore,
    ttl: int,
    clock: Clock,
) -> WeightedNotebookSnapshotStore:
    return CachedWeightedNotebookSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedNotebookSnapshotQuery:
    """Selects weighted notebook snapshots. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedNotebookSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedNotebookSnapshot]) -> list[WeightedNotebookSnapshot]:
        matched: list[WeightedNotebookSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_notebook_snapshots(
    store: WeightedNotebookSnapshotStore,
    query: WeightedNotebookSnapshotQuery,
) -> list[WeightedNotebookSnapshot]:
    return query.apply(store.list())


@dataclass
class WeightedNotebookSnapshotView:
    """How screens and exports show a weighted notebook snapshot."""

    code_text: str
    label: str
    region: str
    row_count: str
    partition: str
    version_text: str
    status_label: str


def to_weighted_notebook_snapshot_view(item: WeightedNotebookSnapshot) -> WeightedNotebookSnapshotView:
    return WeightedNotebookSnapshotView(
        code_text=item.code,
        label=item.label,
        region=truncate(item.region, 64),
        row_count=str(item.row_count),
        partition=truncate(item.partition, 64),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_notebook_snapshot_views(
    items: list[WeightedNotebookSnapshot],
) -> list[WeightedNotebookSnapshotView]:
    views: list[WeightedNotebookSnapshotView] = []
    for item in items:
        views.append(to_weighted_notebook_snapshot_view(item))
    return views


def sum_weighted_notebook_snapshot_view(view: WeightedNotebookSnapshotView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_version = int(view.version_text)
    return float(parsed_row_count) + float(parsed_version)


@dataclass
class WeightedNotebookSnapshotReport:
    """Totals of weighted notebook snapshots by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_notebook_snapshot_report(
    title: str,
    items: list[WeightedNotebookSnapshot],
    clock: Clock,
) -> WeightedNotebookSnapshotReport:
    groups: dict[str, list[WeightedNotebookSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedNotebookSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return WeightedNotebookSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_notebook_snapshot(score: float) -> str:
    """Names the band a weighted notebook snapshot score falls in."""
    if score < 6.7:
        return "high"
    if score < 45.5:
        return "medium"
    return "low"


def normalize_weighted_notebook_snapshot_code(code: str) -> str:
    """Puts a weighted notebook snapshot code in its canonical WNS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WNS-"):
        return clean
    return f"WNS-{clean.replace(' ', '-')}"


def weighted_notebook_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_weighted_notebook_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
