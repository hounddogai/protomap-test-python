"""Default mapping records: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultMappingRecordStatus(StrEnum):
    """Where a default mapping record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultMappingRecord:
    """One default mapping record, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    model_id: str
    score: float
    ratio: float
    timezone: str
    description: str
    schema_version: int
    sample_rate: float
    window_days: int
    status: DefaultMappingRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMappingRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultMappingRecordStatus) -> bool:
        match self.status:
            case DefaultMappingRecordStatus.OPEN:
                return next_ == DefaultMappingRecordStatus.RESOLVED
            case DefaultMappingRecordStatus.IN_REVIEW:
                return next_ == DefaultMappingRecordStatus.RESOLVED or next_ == DefaultMappingRecordStatus.REOPENED
            case DefaultMappingRecordStatus.RESOLVED:
                match next_:
                    case DefaultMappingRecordStatus.ARCHIVED:
                        return True
                return False
            case DefaultMappingRecordStatus.REOPENED:
                return next_ == DefaultMappingRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultMappingRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default mapping record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.sample_rate + float(self.window_days), 2)

    def copy(self) -> DefaultMappingRecord:
        return DefaultMappingRecord(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            model_id=self.model_id,
            score=self.score,
            ratio=self.ratio,
            timezone=self.timezone,
            description=self.description,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_mapping_record(code: str, title: str) -> DefaultMappingRecord:
    """Starts a default mapping record in status open."""
    return DefaultMappingRecord(
        code=code,
        title=title,
        job_id="",
        model_id="",
        score=0.0,
        ratio=0.0,
        timezone="",
        description="",
        schema_version=0,
        sample_rate=0.0,
        window_days=0,
        status=DefaultMappingRecordStatus.OPEN,
    )


class DefaultMappingRecordRule(Protocol):
    """A rule a default mapping record must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMappingRecord) -> list[str]: ...


@dataclass
class DefaultMappingRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultMappingRecord) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class DefaultMappingRecordRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultMappingRecord) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultMappingRecordRequiredModelIdRule:
    message: str

    def check(self, item: DefaultMappingRecord) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMappingRecordRequiredJobIdRule:
    message: str

    def check(self, item: DefaultMappingRecord) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMappingRecordRequiredTitleRule:
    message: str

    def check(self, item: DefaultMappingRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMappingRecordValidatorExtra:
    """Runs every rule of a default mapping record."""

    rules: list[DefaultMappingRecordRule]

    def validate(self, item: DefaultMappingRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultMappingRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMappingRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_mapping_record_validator() -> DefaultMappingRecordValidatorExtra:
    return DefaultMappingRecordValidatorExtra(
        rules=[DefaultMappingRecordSchemaVersionRangeRule(min=3600, max=3600), DefaultMappingRecordRatioRangeRule(min=5.7, max=3587.2), DefaultMappingRecordRequiredModelIdRule(message="default mapping record needs this field"), DefaultMappingRecordRequiredJobIdRule(message="default mapping record needs this field"), DefaultMappingRecordRequiredTitleRule(message="default mapping record needs a value")],
    )


class DefaultMappingRecordStore(Protocol):
    """Keeps default mapping records by code."""

    def find(self, code: str) -> DefaultMappingRecord | None: ...

    def save(self, item: DefaultMappingRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMappingRecord]: ...


@dataclass
class MemoryDefaultMappingRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMappingRecord]
    order: list[str]

    def find(self, code: str) -> DefaultMappingRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMappingRecord) -> None:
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

    def list(self) -> list[DefaultMappingRecord]:
        out: list[DefaultMappingRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_mapping_record_store() -> DefaultMappingRecordStore:
    return MemoryDefaultMappingRecordStore(items={}, order=[])


@dataclass
class CachedDefaultMappingRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMappingRecordStore
    entries: dict[str, DefaultMappingRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMappingRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMappingRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMappingRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMappingRecord]:
        return self.inner.list()


def new_cached_default_mapping_record_store(
    inner: MemoryDefaultMappingRecordStore,
    ttl: int,
    clock: Clock,
) -> DefaultMappingRecordStore:
    return CachedDefaultMappingRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultMappingRecordQuery:
    """Selects default mapping records. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMappingRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMappingRecord]) -> list[DefaultMappingRecord]:
        matched: list[DefaultMappingRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_mapping_records(
    store: DefaultMappingRecordStore,
    query: DefaultMappingRecordQuery,
) -> list[DefaultMappingRecord]:
    return query.apply(store.list())


class DefaultMappingRecordFactor(Protocol):
    """One step of the default mapping record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMappingRecord, value: float) -> float: ...


@dataclass
class TieredDefaultMappingRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMappingRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultMappingRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultMappingRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultMappingRecordWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: DefaultMappingRecord, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class DefaultMappingRecordEngineExtra:
    """Runs the default mapping record steps in order and keeps a trace of each."""

    steps: list[DefaultMappingRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultMappingRecord) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[DefaultMappingRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_mapping_record_engine() -> DefaultMappingRecordEngineExtra:
    return DefaultMappingRecordEngineExtra(
        steps=[TieredDefaultMappingRecordAdjuster(bounds=[430.0, 2650.0], rates=[1.11, 1.08]), PercentDefaultMappingRecordAdjuster(percent=-19.4), DefaultMappingRecordWindowDaysOffsetAdjuster(weight=0.24)],
        trace=[],
        floor=4.2,
        ceiling=85704.8,
    )


@dataclass
class DefaultMappingRecordReport:
    """Totals of default mapping records by title."""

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


def build_default_mapping_record_report(
    title: str,
    items: list[DefaultMappingRecord],
    clock: Clock,
) -> DefaultMappingRecordReport:
    groups: dict[str, list[DefaultMappingRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultMappingRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DefaultMappingRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultMappingRecordManager:
    """Moves default mapping records through their life cycle and keeps a journal of what it did."""

    store: DefaultMappingRecordStore
    validator: DefaultMappingRecordValidatorExtra
    clock: Clock
    journal: list[str]
    engine: DefaultMappingRecordEngineExtra

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default mapping record {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultMappingRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default mapping record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultMappingRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default mapping record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_mapping_record_manager(
    store: DefaultMappingRecordStore,
    clock: Clock,
) -> DefaultMappingRecordManager:
    return DefaultMappingRecordManager(
        store=store,
        validator=default_default_mapping_record_validator(),
        clock=clock,
        journal=[],
        engine=default_default_mapping_record_engine(),
    )


def default_mapping_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_mapping_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79658.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79658.0:
            break
        spent += amount
        accepted += 1
    return accepted
