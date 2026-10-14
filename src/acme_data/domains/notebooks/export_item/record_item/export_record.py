"""Export records: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportRecordStatus(StrEnum):
    """Where a export record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExportRecord:
    """The record of a export record and its current status."""

    code: str
    label: str
    region: str
    active: bool
    null_ratio: float
    bytes_scanned: int
    status: ExportRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExportRecordStatus) -> bool:
        match self.status:
            case ExportRecordStatus.IDLE:
                return next_ == ExportRecordStatus.WARMING
            case ExportRecordStatus.WARMING:
                match next_:
                    case ExportRecordStatus.DRAINING:
                        return True
                return False
            case ExportRecordStatus.READY:
                return next_ == ExportRecordStatus.STOPPED
            case ExportRecordStatus.DRAINING:
                return next_ == ExportRecordStatus.STOPPED
        return False

    def move_to(self, next_: ExportRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(self.null_ratio + float(self.bytes_scanned), 2)

    def copy(self) -> ExportRecord:
        return ExportRecord(
            code=self.code,
            label=self.label,
            region=self.region,
            active=self.active,
            null_ratio=self.null_ratio,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_export_record(code: str, label: str) -> ExportRecord:
    """Starts a export record in status idle."""
    return ExportRecord(
        code=code,
        label=label,
        region="",
        active=False,
        null_ratio=0.0,
        bytes_scanned=0,
        status=ExportRecordStatus.IDLE,
    )


class ExportRecordRule(Protocol):
    """A rule a export record must pass. Check returns its problems, or none."""

    def check(self, item: ExportRecord) -> list[str]: ...


@dataclass
class ExportRecordNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExportRecord) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportRecordActiveGuardRule:
    limit: float

    def check(self, item: ExportRecord) -> list[str]:
        if item.active and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while active"]
        return []


@dataclass
class ExportRecordCodeLengthRule:
    max_length: int

    def check(self, item: ExportRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportRecordRequiredCodeRule:
    message: str

    def check(self, item: ExportRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportRecordRequiredLabelRule:
    message: str

    def check(self, item: ExportRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportRecordValidator:
    """Runs every rule of a export record."""

    rules: list[ExportRecordRule]

    def validate(self, item: ExportRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_record_validator() -> ExportRecordValidator:
    return ExportRecordValidator(
        rules=[ExportRecordNullRatioRangeRule(min=1.2, max=4498.0), ExportRecordActiveGuardRule(limit=3.4), ExportRecordCodeLengthRule(max_length=16), ExportRecordRequiredCodeRule(message="export record needs this field"), ExportRecordRequiredLabelRule(message="export record needs this field")],
    )


class ExportRecordStore(Protocol):
    """Keeps export records by code."""

    def find(self, code: str) -> ExportRecord | None: ...

    def save(self, item: ExportRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportRecord]: ...


@dataclass
class MemoryExportRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportRecord]
    order: list[str]

    def find(self, code: str) -> ExportRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportRecord) -> None:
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

    def list(self) -> list[ExportRecord]:
        out: list[ExportRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_record_store() -> ExportRecordStore:
    return MemoryExportRecordStore(items={}, order=[])


@dataclass
class CachedExportRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportRecordStore
    entries: dict[str, ExportRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportRecord]:
        return self.inner.list()


def new_cached_export_record_store(inner: MemoryExportRecordStore, ttl: int, clock: Clock) -> ExportRecordStore:
    return CachedExportRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportRecordQuery:
    """Selects export records. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportRecord]) -> list[ExportRecord]:
        matched: list[ExportRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_records(store: ExportRecordStore, query: ExportRecordQuery) -> list[ExportRecord]:
    return query.apply(store.list())


class ExportRecordStep(Protocol):
    """One step of the export record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportRecord, value: float) -> float: ...


@dataclass
class TieredExportRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExportRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportRecordBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ExportRecord, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentExportRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportRecordEngine:
    """Runs the export record steps in order and keeps a trace of each."""

    steps: list[ExportRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportRecord) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ExportRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_record_engine(flags: Registry) -> ExportRecordEngine:
    return ExportRecordEngine(
        steps=[TieredExportRecordAdjuster(bounds=[159.0, 2787.0, 5996.0, 7094.0], rates=[0.92, 1.08, 1.18, 0.94]), FlaggedExportRecordAdjuster(flags=flags, flag="export-record-rolling", percent=-6.0), ExportRecordBytesScannedOffsetAdjuster(weight=1.88), PercentExportRecordAdjuster(percent=7.0)],
        trace=[],
        floor=1.9,
        ceiling=55810.8,
    )


@dataclass
class ExportRecordReport:
    """Totals of export records by region."""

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


def build_export_record_report(title: str, items: list[ExportRecord], clock: Clock) -> ExportRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ExportRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_export_record_code(code: str) -> str:
    """Puts a export record code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"


def classify_export_record(score: float) -> str:
    """Names the band a export record score falls in."""
    if score < 5.6:
        return "ok"
    if score < 43.7:
        return "medium"
    if score < 50.7:
        return "low"
    if score < 71.0:
        return "elevated"
    return "high"


def probe_export_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def export_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
