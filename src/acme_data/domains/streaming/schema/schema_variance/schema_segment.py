"""Schema segments: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaSegmentStatus(StrEnum):
    """Where a schema segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaSegment:
    """The record of a schema segment and its current status."""

    code: str
    title: str
    region: str
    null_ratio: float
    approved: bool
    attributes: dict[str, str]
    priority: int
    status: SchemaSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaSegmentStatus) -> bool:
        match self.status:
            case SchemaSegmentStatus.CREATED:
                match next_:
                    case SchemaSegmentStatus.RETIRED:
                        return True
                return False
            case SchemaSegmentStatus.VALIDATED:
                match next_:
                    case SchemaSegmentStatus.PUBLISHED:
                        return True
                return False
            case SchemaSegmentStatus.PUBLISHED:
                match next_:
                    case SchemaSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema segment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.null_ratio - float(self.priority), 2)

    def copy(self) -> SchemaSegment:
        return SchemaSegment(
            code=self.code,
            title=self.title,
            region=self.region,
            null_ratio=self.null_ratio,
            approved=self.approved,
            attributes=self.attributes,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_schema_segment(code: str, title: str) -> SchemaSegment:
    """Starts a schema segment in status created."""
    return SchemaSegment(
        code=code,
        title=title,
        region="",
        null_ratio=0.0,
        approved=False,
        attributes={},
        priority=0,
        status=SchemaSegmentStatus.CREATED,
    )


class SchemaSegmentRule(Protocol):
    """A rule a schema segment must pass. Check returns its problems, or none."""

    def check(self, item: SchemaSegment) -> list[str]: ...


@dataclass
class SchemaSegmentCodePrefixRule:
    prefix: str

    def check(self, item: SchemaSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaSegmentAllowedRegionRule:
    allowed: list[str]

    def check(self, item: SchemaSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is blocked"]
        return []


@dataclass
class SchemaSegmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SchemaSegment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaSegmentValidator:
    """Runs every rule of a schema segment."""

    rules: list[SchemaSegmentRule]

    def validate(self, item: SchemaSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_segment_validator() -> SchemaSegmentValidator:
    return SchemaSegmentValidator(
        rules=[SchemaSegmentCodePrefixRule(prefix="REF"), SchemaSegmentAllowedRegionRule(allowed=["regional"]), SchemaSegmentNullRatioRangeRule(min=3.6, max=2181.6)],
    )


class SchemaSegmentStore(Protocol):
    """Keeps schema segments by code."""

    def find(self, code: str) -> SchemaSegment | None: ...

    def save(self, item: SchemaSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaSegment]: ...


@dataclass
class MemorySchemaSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaSegment]
    order: list[str]

    def find(self, code: str) -> SchemaSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaSegment) -> None:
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

    def list(self) -> list[SchemaSegment]:
        out: list[SchemaSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_segment_store() -> SchemaSegmentStore:
    return MemorySchemaSegmentStore(items={}, order=[])


@dataclass
class CachedSchemaSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaSegmentStore
    entries: dict[str, SchemaSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaSegment]:
        return self.inner.list()


def new_cached_schema_segment_store(inner: MemorySchemaSegmentStore, ttl: int, clock: Clock) -> SchemaSegmentStore:
    return CachedSchemaSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaSegmentQuery:
    """Selects schema segments. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaSegment]) -> list[SchemaSegment]:
        matched: list[SchemaSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_segments(store: SchemaSegmentStore, query: SchemaSegmentQuery) -> list[SchemaSegment]:
    return query.apply(store.list())


class SchemaSegmentFactor(Protocol):
    """One step of the schema segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaSegment, value: float) -> float: ...


@dataclass
class TieredSchemaSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaSegmentNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: SchemaSegment, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedSchemaSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSchemaSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionSchemaSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SchemaSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSchemaSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaSegmentEngine:
    """Runs the schema segment steps in order and keeps a trace of each."""

    steps: list[SchemaSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaSegment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[SchemaSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_segment_engine(flags: Registry) -> SchemaSegmentEngine:
    return SchemaSegmentEngine(
        steps=[TieredSchemaSegmentAdjuster(bounds=[1255.0, 3931.0], rates=[1.15, 1.15]), SchemaSegmentNullRatioOffsetAdjuster(weight=0.93), FlaggedSchemaSegmentAdjuster(flags=flags, flag="schema-segment-adaptive", percent=-9.4), PercentSchemaSegmentAdjuster(percent=2.8), RegionSchemaSegmentAdjuster(factors={"east": 1.29, "north": 1.16, "central": 1.24}), MinimumSchemaSegmentAdjuster(minimum=14.7)],
        trace=[],
        floor=1.0,
        ceiling=17657.0,
    )


@dataclass
class SchemaSegmentReport:
    """Totals of schema segments by region."""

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


def build_schema_segment_report(title: str, items: list[SchemaSegment], clock: Clock) -> SchemaSegmentReport:
    groups: dict[str, list[SchemaSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return SchemaSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaSegmentService:
    """Moves schema segments through their life cycle and keeps a journal of what it did."""

    store: SchemaSegmentStore
    validator: SchemaSegmentValidator
    clock: Clock
    journal: list[str]
    engine: SchemaSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema segment {code} not found")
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


def new_schema_segment_service(store: SchemaSegmentStore, clock: Clock, flags: Registry) -> SchemaSegmentService:
    return SchemaSegmentService(
        store=store,
        validator=default_schema_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_segment_engine(flags),
    )


def normalize_schema_segment_code(code: str) -> str:
    """Puts a schema segment code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def schema_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
