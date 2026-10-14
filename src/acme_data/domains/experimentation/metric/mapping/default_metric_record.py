"""Default metric records: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultMetricRecordStatus(StrEnum):
    """Where a default metric record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultMetricRecord:
    """One default metric record, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    notes: str
    bytes_scanned: int
    status: DefaultMetricRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMetricRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultMetricRecordStatus) -> bool:
        match self.status:
            case DefaultMetricRecordStatus.CREATED:
                match next_:
                    case DefaultMetricRecordStatus.RETIRED:
                        return True
                return False
            case DefaultMetricRecordStatus.VALIDATED:
                return next_ == DefaultMetricRecordStatus.RETIRED
            case DefaultMetricRecordStatus.PUBLISHED:
                return next_ == DefaultMetricRecordStatus.RETIRED
        return False

    def move_to(self, next_: DefaultMetricRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default metric record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.row_count), 2)

    def copy(self) -> DefaultMetricRecord:
        return DefaultMetricRecord(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_metric_record(code: str, name: str) -> DefaultMetricRecord:
    """Starts a default metric record in status created."""
    return DefaultMetricRecord(
        code=code,
        name=name,
        row_count=0,
        notes="",
        bytes_scanned=0,
        status=DefaultMetricRecordStatus.CREATED,
    )


class DefaultMetricRecordStore(Protocol):
    """Keeps default metric records by code."""

    def find(self, code: str) -> DefaultMetricRecord | None: ...

    def save(self, item: DefaultMetricRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMetricRecord]: ...


@dataclass
class MemoryDefaultMetricRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMetricRecord]
    order: list[str]

    def find(self, code: str) -> DefaultMetricRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMetricRecord) -> None:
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

    def list(self) -> list[DefaultMetricRecord]:
        out: list[DefaultMetricRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_metric_record_store() -> DefaultMetricRecordStore:
    return MemoryDefaultMetricRecordStore(items={}, order=[])


@dataclass
class CachedDefaultMetricRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMetricRecordStore
    entries: dict[str, DefaultMetricRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMetricRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMetricRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMetricRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMetricRecord]:
        return self.inner.list()


def new_cached_default_metric_record_store(
    inner: MemoryDefaultMetricRecordStore,
    ttl: int,
    clock: Clock,
) -> DefaultMetricRecordStore:
    return CachedDefaultMetricRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMetricRecordQuery:
    """Selects default metric records. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMetricRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMetricRecord]) -> list[DefaultMetricRecord]:
        matched: list[DefaultMetricRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_metric_records(
    store: DefaultMetricRecordStore,
    query: DefaultMetricRecordQuery,
) -> list[DefaultMetricRecord]:
    return query.apply(store.list())


class DefaultMetricRecordModifier(Protocol):
    """One step of the default metric record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMetricRecord, value: float) -> float: ...


@dataclass
class RoundingDefaultMetricRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultMetricRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultMetricRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultMetricRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultMetricRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMetricRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultMetricRecordEngine:
    """Runs the default metric record steps in order and keeps a trace of each."""

    steps: list[DefaultMetricRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultMetricRecord) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultMetricRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_metric_record_engine() -> DefaultMetricRecordEngine:
    return DefaultMetricRecordEngine(
        steps=[RoundingDefaultMetricRecordAdjuster(step=0.25), PercentDefaultMetricRecordAdjuster(percent=-4.1), TieredDefaultMetricRecordAdjuster(bounds=[5366.0, 9317.0], rates=[0.97, 1.12])],
        trace=[],
        floor=0.2,
        ceiling=10061.9,
    )


@dataclass
class DefaultMetricRecordView:
    """How screens and exports show a default metric record."""

    code_text: str
    name: str
    row_count: str
    notes_text: str
    bytes_scanned: str
    status_label: str


def to_default_metric_record_view(item: DefaultMetricRecord) -> DefaultMetricRecordView:
    return DefaultMetricRecordView(
        code_text=truncate(item.code, 80),
        name=item.name,
        row_count=str(item.row_count),
        notes_text=item.notes,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_default_metric_record_views(items: list[DefaultMetricRecord]) -> list[DefaultMetricRecordView]:
    views: list[DefaultMetricRecordView] = []
    for item in items:
        views.append(to_default_metric_record_view(item))
    return views


def sum_default_metric_record_view(view: DefaultMetricRecordView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_row_count) + float(parsed_bytes_scanned)


@dataclass
class DefaultMetricRecordReport:
    """Totals of default metric records by name."""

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


def build_default_metric_record_report(
    title: str,
    items: list[DefaultMetricRecord],
    clock: Clock,
) -> DefaultMetricRecordReport:
    groups: dict[str, list[DefaultMetricRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultMetricRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return DefaultMetricRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_metric_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_metric_record_code(code: str) -> str:
    """Puts a default metric record code in its canonical DMR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DMR-"):
        return clean
    return f"DMR-{clean.replace(' ', '-')}"


def probe_default_metric_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-metric-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_metric_record(score: float) -> str:
    """Names the band a default metric record score falls in."""
    if score < 8.1:
        return "minimal"
    if score < 58.7:
        return "critical"
    return "ok"
