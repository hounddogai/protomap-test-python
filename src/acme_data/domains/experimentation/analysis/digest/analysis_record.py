"""Analysis records: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisRecordStatus(StrEnum):
    """Where a analysis record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisRecord:
    """A analysis record. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    version: int
    limit: int
    region: str
    tags: list[str]
    status: AnalysisRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisRecordStatus) -> bool:
        match self.status:
            case AnalysisRecordStatus.CREATED:
                match next_:
                    case AnalysisRecordStatus.VALIDATED | AnalysisRecordStatus.PUBLISHED:
                        return True
                return False
            case AnalysisRecordStatus.VALIDATED:
                match next_:
                    case AnalysisRecordStatus.RETIRED:
                        return True
                return False
            case AnalysisRecordStatus.PUBLISHED:
                return next_ == AnalysisRecordStatus.RETIRED
        return False

    def move_to(self, next_: AnalysisRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.version) * float(self.limit), 2)

    def copy(self) -> AnalysisRecord:
        return AnalysisRecord(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            version=self.version,
            limit=self.limit,
            region=self.region,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_analysis_record(code: str, label: str) -> AnalysisRecord:
    """Starts a analysis record in status created."""
    return AnalysisRecord(
        code=code,
        label=label,
        job_id="",
        version=0,
        limit=0,
        region="",
        tags=[],
        status=AnalysisRecordStatus.CREATED,
    )


class AnalysisRecordRule(Protocol):
    """A rule a analysis record must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisRecord) -> list[str]: ...


@dataclass
class AnalysisRecordCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisRecordJobIdLengthRule:
    max_length: int

    def check(self, item: AnalysisRecord) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisRecordAllowedRegionRule:
    allowed: list[str]

    def check(self, item: AnalysisRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is stale"]
        return []


@dataclass
class AnalysisRecordValidator:
    """Runs every rule of a analysis record."""

    rules: list[AnalysisRecordRule]

    def validate(self, item: AnalysisRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_record_validator() -> AnalysisRecordValidator:
    return AnalysisRecordValidator(
        rules=[AnalysisRecordCodeLengthRule(max_length=120), AnalysisRecordJobIdLengthRule(max_length=80), AnalysisRecordAllowedRegionRule(allowed=[])],
    )


class AnalysisRecordStore(Protocol):
    """Keeps analysis records by code."""

    def find(self, code: str) -> AnalysisRecord | None: ...

    def save(self, item: AnalysisRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisRecord]: ...


@dataclass
class MemoryAnalysisRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisRecord]
    order: list[str]

    def find(self, code: str) -> AnalysisRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisRecord) -> None:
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

    def list(self) -> list[AnalysisRecord]:
        out: list[AnalysisRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_record_store() -> AnalysisRecordStore:
    return MemoryAnalysisRecordStore(items={}, order=[])


@dataclass
class CachedAnalysisRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisRecordStore
    entries: dict[str, AnalysisRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisRecord]:
        return self.inner.list()


def new_cached_analysis_record_store(
    inner: MemoryAnalysisRecordStore,
    ttl: int,
    clock: Clock,
) -> AnalysisRecordStore:
    return CachedAnalysisRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisRecordQuery:
    """Selects analysis records. Empty fields match all."""

    region: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisRecord]) -> list[AnalysisRecord]:
        matched: list[AnalysisRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_records(store: AnalysisRecordStore, query: AnalysisRecordQuery) -> list[AnalysisRecord]:
    return query.apply(store.list())


class AnalysisRecordModifier(Protocol):
    """One step of the analysis record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisRecord, value: float) -> float: ...


@dataclass
class MinimumAnalysisRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAnalysisRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAnalysisRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionAnalysisRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: AnalysisRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAnalysisRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AnalysisRecordVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: AnalysisRecord, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class AnalysisRecordEngine:
    """Runs the analysis record steps in order and keeps a trace of each."""

    steps: list[AnalysisRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AnalysisRecord) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AnalysisRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_analysis_record_engine() -> AnalysisRecordEngine:
    return AnalysisRecordEngine(
        steps=[MinimumAnalysisRecordAdjuster(minimum=46.5), PercentAnalysisRecordAdjuster(percent=11.1), RoundingAnalysisRecordAdjuster(step=0.5), RegionAnalysisRecordAdjuster(factors={"online": 1.4, "east": 0.91, "central": 0.84}), CapAnalysisRecordAdjuster(cap=37831.0), AnalysisRecordVersionOffsetAdjuster(weight=0.91)],
        trace=[],
        floor=4.8,
        ceiling=74849.1,
    )


@dataclass
class AnalysisRecordReport:
    """Totals of analysis records by region."""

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


def build_analysis_record_report(title: str, items: list[AnalysisRecord], clock: Clock) -> AnalysisRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisRecordManager:
    """Moves analysis records through their life cycle and keeps a journal of what it did."""

    store: AnalysisRecordStore
    validator: AnalysisRecordValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis record {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_analysis_record_manager(store: AnalysisRecordStore, clock: Clock) -> AnalysisRecordManager:
    return AnalysisRecordManager(
        store=store,
        validator=default_analysis_record_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_record_engine(),
    )


def merge_analysis_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
