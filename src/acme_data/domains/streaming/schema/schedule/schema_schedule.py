"""Schema schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaScheduleStatus(StrEnum):
    """Where a schema schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SchemaSchedule:
    """A schema schedule as the schema team keeps it."""

    code: str
    name: str
    revision: int
    country: str
    region: str
    status: SchemaScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SchemaScheduleStatus) -> bool:
        match self.status:
            case SchemaScheduleStatus.OPEN:
                match next_:
                    case SchemaScheduleStatus.REOPENED:
                        return True
                return False
            case SchemaScheduleStatus.IN_REVIEW:
                return next_ == SchemaScheduleStatus.RESOLVED or next_ == SchemaScheduleStatus.REOPENED
            case SchemaScheduleStatus.RESOLVED:
                match next_:
                    case SchemaScheduleStatus.REOPENED | SchemaScheduleStatus.ARCHIVED:
                        return True
                return False
            case SchemaScheduleStatus.REOPENED:
                return next_ == SchemaScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: SchemaScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'schema schedule'} {self.code}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> SchemaSchedule:
        return SchemaSchedule(
            code=self.code,
            name=self.name,
            revision=self.revision,
            country=self.country,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schema_schedule(code: str, name: str) -> SchemaSchedule:
    """Starts a schema schedule in status open."""
    return SchemaSchedule(code=code, name=name, revision=0, country="", region="", status=SchemaScheduleStatus.OPEN)


class SchemaScheduleRule(Protocol):
    """A rule a schema schedule must pass. Check returns its problems, or none."""

    def check(self, item: SchemaSchedule) -> list[str]: ...


@dataclass
class SchemaScheduleCodeLengthRule:
    max_length: int

    def check(self, item: SchemaSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaScheduleCodePrefixRule:
    prefix: str

    def check(self, item: SchemaSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaScheduleAllowedRegionRule:
    allowed: list[str]

    def check(self, item: SchemaSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is out of range"]
        return []


@dataclass
class SchemaScheduleValidator:
    """Runs every rule of a schema schedule."""

    rules: list[SchemaScheduleRule]

    def validate(self, item: SchemaSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_schedule_validator() -> SchemaScheduleValidator:
    return SchemaScheduleValidator(
        rules=[SchemaScheduleCodeLengthRule(max_length=32), SchemaScheduleCodePrefixRule(prefix="Q"), SchemaScheduleAllowedRegionRule(allowed=["tiered", "tiered"])],
    )


class SchemaScheduleStore(Protocol):
    """Keeps schema schedules by code."""

    def find(self, code: str) -> SchemaSchedule | None: ...

    def save(self, item: SchemaSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaSchedule]: ...


@dataclass
class MemorySchemaScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaSchedule]
    order: list[str]

    def find(self, code: str) -> SchemaSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaSchedule) -> None:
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

    def list(self) -> list[SchemaSchedule]:
        out: list[SchemaSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_schedule_store() -> SchemaScheduleStore:
    return MemorySchemaScheduleStore(items={}, order=[])


@dataclass
class CachedSchemaScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaScheduleStore
    entries: dict[str, SchemaSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaSchedule]:
        return self.inner.list()


def new_cached_schema_schedule_store(
    inner: MemorySchemaScheduleStore,
    ttl: int,
    clock: Clock,
) -> SchemaScheduleStore:
    return CachedSchemaScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaScheduleQuery:
    """Selects schema schedules. Empty fields match all."""

    country: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaSchedule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaSchedule]) -> list[SchemaSchedule]:
        matched: list[SchemaSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_schedules(store: SchemaScheduleStore, query: SchemaScheduleQuery) -> list[SchemaSchedule]:
    return query.apply(store.list())


class SchemaScheduleModifier(Protocol):
    """One step of the schema schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaSchedule, value: float) -> float: ...


@dataclass
class CapSchemaScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SchemaScheduleRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SchemaSchedule, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentSchemaScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountrySchemaScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SchemaSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaScheduleEngine:
    """Runs the schema schedule steps in order and keeps a trace of each."""

    steps: list[SchemaScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaSchedule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_schedule_engine() -> SchemaScheduleEngine:
    return SchemaScheduleEngine(
        steps=[CapSchemaScheduleAdjuster(cap=2574.0), SchemaScheduleRevisionOffsetAdjuster(weight=1.23), PercentSchemaScheduleAdjuster(percent=-2.4), CountrySchemaScheduleAdjuster(factors={"north": 0.71}), TieredSchemaScheduleAdjuster(bounds=[3067.0, 3877.0, 6195.0, 7704.0], rates=[1.12, 0.84, 1.12, 0.88])],
        trace=[],
        floor=4.7,
        ceiling=84456.2,
    )


@dataclass
class SchemaScheduleView:
    """How screens and exports show a schema schedule."""

    code: str
    name: str
    revision: str
    country: str
    region_text: str
    status_label: str


def to_schema_schedule_view(item: SchemaSchedule) -> SchemaScheduleView:
    return SchemaScheduleView(
        code=item.code,
        name=item.name,
        revision=str(item.revision),
        country=item.country,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_schema_schedule_views(items: list[SchemaSchedule]) -> list[SchemaScheduleView]:
    views: list[SchemaScheduleView] = []
    for item in items:
        views.append(to_schema_schedule_view(item))
    return views


def sum_schema_schedule_view(view: SchemaScheduleView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class SchemaScheduleReport:
    """Totals of schema schedules by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_schema_schedule_report(title: str, items: list[SchemaSchedule], clock: Clock) -> SchemaScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SchemaScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaScheduleManager:
    """Moves schema schedules through their life cycle and keeps a journal of what it did."""

    store: SchemaScheduleStore
    validator: SchemaScheduleValidator
    clock: Clock
    journal: list[str]
    engine: SchemaScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema schedule {code} not found")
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


def new_schema_schedule_manager(store: SchemaScheduleStore, clock: Clock) -> SchemaScheduleManager:
    return SchemaScheduleManager(
        store=store,
        validator=default_schema_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_schedule_engine(),
    )


def schema_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_schema_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_schema_schedule(score: float) -> str:
    """Names the band a schema schedule score falls in."""
    if score < 22.7:
        return "high"
    if score < 55.4:
        return "critical"
    if score < 65.0:
        return "elevated"
    return "ok"
