"""Legacy cell run records: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCellRunRecordStatus(StrEnum):
    """Where a legacy cell run record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyCellRunRecord:
    """The record of a legacy cell run record and its current status."""

    code: str
    title: str
    accuracy: float
    reviewer: str
    batch_size: int
    retries: int
    segment: str
    limit: int
    revision: int
    region: str
    rate: float
    status: LegacyCellRunRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunRecordStatus) -> bool:
        match self.status:
            case LegacyCellRunRecordStatus.CREATED:
                match next_:
                    case LegacyCellRunRecordStatus.VALIDATED:
                        return True
                return False
            case LegacyCellRunRecordStatus.VALIDATED:
                return next_ == LegacyCellRunRecordStatus.PUBLISHED or next_ == LegacyCellRunRecordStatus.RETIRED
            case LegacyCellRunRecordStatus.PUBLISHED:
                return next_ == LegacyCellRunRecordStatus.RETIRED
        return False

    def move_to(self, next_: LegacyCellRunRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.retries) * self.rate, 2)

    def copy(self) -> LegacyCellRunRecord:
        return LegacyCellRunRecord(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            retries=self.retries,
            segment=self.segment,
            limit=self.limit,
            revision=self.revision,
            region=self.region,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_cell_run_record(code: str, title: str) -> LegacyCellRunRecord:
    """Starts a legacy cell run record in status created."""
    return LegacyCellRunRecord(
        code=code,
        title=title,
        accuracy=0.0,
        reviewer="",
        batch_size=0,
        retries=0,
        segment="",
        limit=0,
        revision=0,
        region="",
        rate=0.0,
        status=LegacyCellRunRecordStatus.CREATED,
    )


class LegacyCellRunRecordRule(Protocol):
    """A rule a legacy cell run record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCellRunRecord) -> list[str]: ...


@dataclass
class LegacyCellRunRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCellRunRecord) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunRecordRequiredCodeRule:
    message: str

    def check(self, item: LegacyCellRunRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunRecordTitleLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCellRunRecord) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunRecordCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunRecordRequiredReviewerRule:
    message: str

    def check(self, item: LegacyCellRunRecord) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunRecordValidator:
    """Runs every rule of a legacy cell run record."""

    rules: list[LegacyCellRunRecordRule]

    def validate(self, item: LegacyCellRunRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCellRunRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCellRunRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cell_run_record_validator() -> LegacyCellRunRecordValidator:
    return LegacyCellRunRecordValidator(
        rules=[LegacyCellRunRecordAccuracyRangeRule(min=4.4, max=2981.5), LegacyCellRunRecordRequiredCodeRule(message="legacy cell run record needs this field"), LegacyCellRunRecordTitleLengthRule(max_length=120), LegacyCellRunRecordBatchSizeRangeRule(min=64, max=86400), LegacyCellRunRecordCodeLengthRule(max_length=3600), LegacyCellRunRecordRequiredReviewerRule(message="legacy cell run record needs a value")],
    )


class LegacyCellRunRecordStore(Protocol):
    """Keeps legacy cell run records by code."""

    def find(self, code: str) -> LegacyCellRunRecord | None: ...

    def save(self, item: LegacyCellRunRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCellRunRecord]: ...


@dataclass
class MemoryLegacyCellRunRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCellRunRecord]
    order: list[str]

    def find(self, code: str) -> LegacyCellRunRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCellRunRecord) -> None:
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

    def list(self) -> list[LegacyCellRunRecord]:
        out: list[LegacyCellRunRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cell_run_record_store() -> LegacyCellRunRecordStore:
    return MemoryLegacyCellRunRecordStore(items={}, order=[])


@dataclass
class CachedLegacyCellRunRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCellRunRecordStore
    entries: dict[str, LegacyCellRunRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCellRunRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCellRunRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCellRunRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCellRunRecord]:
        return self.inner.list()


def new_cached_legacy_cell_run_record_store(
    inner: MemoryLegacyCellRunRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyCellRunRecordStore:
    return CachedLegacyCellRunRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCellRunRecordQuery:
    """Selects legacy cell run records. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCellRunRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCellRunRecord]) -> list[LegacyCellRunRecord]:
        matched: list[LegacyCellRunRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cell_run_records(
    store: LegacyCellRunRecordStore,
    query: LegacyCellRunRecordQuery,
) -> list[LegacyCellRunRecord]:
    return query.apply(store.list())


class LegacyCellRunRecordModifier(Protocol):
    """One step of the legacy cell run record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCellRunRecord, value: float) -> float: ...


@dataclass
class RoundingLegacyCellRunRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCellRunRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyCellRunRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCellRunRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyCellRunRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCellRunRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLegacyCellRunRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCellRunRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCellRunRecordEngine:
    """Runs the legacy cell run record steps in order and keeps a trace of each."""

    steps: list[LegacyCellRunRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyCellRunRecord) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCellRunRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_cell_run_record_engine(flags: Registry) -> LegacyCellRunRecordEngine:
    return LegacyCellRunRecordEngine(
        steps=[RoundingLegacyCellRunRecordAdjuster(step=0.1), TieredLegacyCellRunRecordAdjuster(bounds=[3241.0, 4596.0, 5206.0], rates=[1.2, 1.11, 0.85]), CapLegacyCellRunRecordAdjuster(cap=21181.0), FlaggedLegacyCellRunRecordAdjuster(flags=flags, flag="legacy-cell-run-record-rolling", percent=-9.1)],
        trace=[],
        floor=0.8,
        ceiling=95347.1,
    )


@dataclass
class LegacyCellRunRecordView:
    """How screens and exports show a legacy cell run record."""

    code: str
    title: str
    accuracy: str
    reviewer: str
    batch_size_text: str
    retries: str
    segment: str
    limit: str
    revision: str
    region: str
    rate_text: str
    status_label: str


def to_legacy_cell_run_record_view(item: LegacyCellRunRecord) -> LegacyCellRunRecordView:
    return LegacyCellRunRecordView(
        code=item.code,
        title=truncate(item.title, 40),
        accuracy=format(item.accuracy, ".2f"),
        reviewer=truncate(item.reviewer, 40),
        batch_size_text=str(item.batch_size),
        retries=str(item.retries),
        segment=item.segment,
        limit=str(item.limit),
        revision=str(item.revision),
        region=item.region,
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cell_run_record_views(items: list[LegacyCellRunRecord]) -> list[LegacyCellRunRecordView]:
    views: list[LegacyCellRunRecordView] = []
    for item in items:
        views.append(to_legacy_cell_run_record_view(item))
    return views


def sum_legacy_cell_run_record_view(view: LegacyCellRunRecordView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_batch_size = int(view.batch_size_text)
    parsed_retries = int(view.retries)
    return parsed_accuracy + float(parsed_batch_size) + float(parsed_retries)


@dataclass
class LegacyCellRunRecordReport:
    """Totals of legacy cell run records by segment."""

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


def build_legacy_cell_run_record_report(
    title: str,
    items: list[LegacyCellRunRecord],
    clock: Clock,
) -> LegacyCellRunRecordReport:
    groups: dict[str, list[LegacyCellRunRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCellRunRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return LegacyCellRunRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_cell_run_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_legacy_cell_run_record(score: float) -> str:
    """Names the band a legacy cell run record score falls in."""
    if score < 42.1:
        return "low"
    if score < 62.6:
        return "minimal"
    return "critical"


def legacy_cell_run_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
