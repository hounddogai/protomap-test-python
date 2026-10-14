"""Fallback schema records: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackSchemaRecordStatus(StrEnum):
    """Where a fallback schema record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackSchemaRecord:
    """One fallback schema record, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    watermark: int
    revision: int
    status: FallbackSchemaRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSchemaRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackSchemaRecordStatus) -> bool:
        match self.status:
            case FallbackSchemaRecordStatus.CREATED:
                match next_:
                    case FallbackSchemaRecordStatus.PUBLISHED:
                        return True
                return False
            case FallbackSchemaRecordStatus.VALIDATED:
                match next_:
                    case FallbackSchemaRecordStatus.PUBLISHED | FallbackSchemaRecordStatus.RETIRED:
                        return True
                return False
            case FallbackSchemaRecordStatus.PUBLISHED:
                return next_ == FallbackSchemaRecordStatus.RETIRED
        return False

    def move_to(self, next_: FallbackSchemaRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schema record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'fallback schema record'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.watermark) - float(self.revision), 2)

    def copy(self) -> FallbackSchemaRecord:
        return FallbackSchemaRecord(
            code=self.code,
            name=self.name,
            unit=self.unit,
            watermark=self.watermark,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_schema_record(code: str, name: str) -> FallbackSchemaRecord:
    """Starts a fallback schema record in status created."""
    return FallbackSchemaRecord(
        code=code,
        name=name,
        unit="",
        watermark=0,
        revision=0,
        status=FallbackSchemaRecordStatus.CREATED,
    )


class FallbackSchemaRecordRule(Protocol):
    """A rule a fallback schema record must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSchemaRecord) -> list[str]: ...


@dataclass
class FallbackSchemaRecordRequiredCodeRule:
    message: str

    def check(self, item: FallbackSchemaRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSchemaRecordRevisionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackSchemaRecord) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class FallbackSchemaRecordNameLengthRule:
    max_length: int

    def check(self, item: FallbackSchemaRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSchemaRecordRequiredNameRule:
    message: str

    def check(self, item: FallbackSchemaRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackSchemaRecordCodeLengthRule:
    max_length: int

    def check(self, item: FallbackSchemaRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSchemaRecordValidator:
    """Runs every rule of a fallback schema record."""

    rules: list[FallbackSchemaRecordRule]

    def validate(self, item: FallbackSchemaRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackSchemaRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSchemaRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schema_record_validator() -> FallbackSchemaRecordValidator:
    return FallbackSchemaRecordValidator(
        rules=[FallbackSchemaRecordRequiredCodeRule(message="fallback schema record needs this field"), FallbackSchemaRecordRevisionRangeRule(min=1000, max=86400), FallbackSchemaRecordNameLengthRule(max_length=86400), FallbackSchemaRecordRequiredNameRule(message="fallback schema record needs this field"), FallbackSchemaRecordCodeLengthRule(max_length=64)],
    )


class FallbackSchemaRecordStore(Protocol):
    """Keeps fallback schema records by code."""

    def find(self, code: str) -> FallbackSchemaRecord | None: ...

    def save(self, item: FallbackSchemaRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSchemaRecord]: ...


@dataclass
class MemoryFallbackSchemaRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSchemaRecord]
    order: list[str]

    def find(self, code: str) -> FallbackSchemaRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSchemaRecord) -> None:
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

    def list(self) -> list[FallbackSchemaRecord]:
        out: list[FallbackSchemaRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schema_record_store() -> FallbackSchemaRecordStore:
    return MemoryFallbackSchemaRecordStore(items={}, order=[])


@dataclass
class CachedFallbackSchemaRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSchemaRecordStore
    entries: dict[str, FallbackSchemaRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSchemaRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSchemaRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSchemaRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSchemaRecord]:
        return self.inner.list()


def new_cached_fallback_schema_record_store(
    inner: MemoryFallbackSchemaRecordStore,
    ttl: int,
    clock: Clock,
) -> FallbackSchemaRecordStore:
    return CachedFallbackSchemaRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSchemaRecordQuery:
    """Selects fallback schema records. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSchemaRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSchemaRecord]) -> list[FallbackSchemaRecord]:
        matched: list[FallbackSchemaRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schema_records(
    store: FallbackSchemaRecordStore,
    query: FallbackSchemaRecordQuery,
) -> list[FallbackSchemaRecord]:
    return query.apply(store.list())


class FallbackSchemaRecordFactor(Protocol):
    """One step of the fallback schema record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackSchemaRecord, value: float) -> float: ...


@dataclass
class MinimumFallbackSchemaRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackSchemaRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackSchemaRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackSchemaRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackSchemaRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackSchemaRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackSchemaRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackSchemaRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackSchemaRecordRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: FallbackSchemaRecord, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FallbackSchemaRecordEngine:
    """Runs the fallback schema record steps in order and keeps a trace of each."""

    steps: list[FallbackSchemaRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackSchemaRecord) -> float:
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

    def evaluate_all(self, items: list[FallbackSchemaRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_schema_record_engine() -> FallbackSchemaRecordEngine:
    return FallbackSchemaRecordEngine(
        steps=[MinimumFallbackSchemaRecordAdjuster(minimum=42.8), TieredFallbackSchemaRecordAdjuster(bounds=[1576.0, 6930.0], rates=[1.01, 1.14]), RoundingFallbackSchemaRecordAdjuster(step=0.05), PercentFallbackSchemaRecordAdjuster(percent=12.3), FallbackSchemaRecordRevisionOffsetAdjuster(weight=1.06)],
        trace=[],
        floor=3.3,
        ceiling=99631.9,
    )


@dataclass
class FallbackSchemaRecordReport:
    """Totals of fallback schema records by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_fallback_schema_record_report(
    title: str,
    items: list[FallbackSchemaRecord],
    clock: Clock,
) -> FallbackSchemaRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackSchemaRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackSchemaRecordManager:
    """Moves fallback schema records through their life cycle and keeps a journal of what it did."""

    store: FallbackSchemaRecordStore
    validator: FallbackSchemaRecordValidator
    clock: Clock
    journal: list[str]
    engine: FallbackSchemaRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema record {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSchemaRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSchemaRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_fallback_schema_record_manager(
    store: FallbackSchemaRecordStore,
    clock: Clock,
) -> FallbackSchemaRecordManager:
    return FallbackSchemaRecordManager(
        store=store,
        validator=default_fallback_schema_record_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_schema_record_engine(),
    )


def merge_fallback_schema_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_schema_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_fallback_schema_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-schema-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
