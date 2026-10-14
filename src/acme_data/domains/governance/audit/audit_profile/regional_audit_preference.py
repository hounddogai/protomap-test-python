"""Regional audit preferences: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalAuditPreferenceStatus(StrEnum):
    """Where a regional audit preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalAuditPreference:
    """One regional audit preference, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    source: str
    schema_version: int
    threshold: float
    capacity: int
    status: RegionalAuditPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAuditPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalAuditPreferenceStatus) -> bool:
        match self.status:
            case RegionalAuditPreferenceStatus.IDLE:
                match next_:
                    case RegionalAuditPreferenceStatus.STOPPED:
                        return True
                return False
            case RegionalAuditPreferenceStatus.WARMING:
                return next_ == RegionalAuditPreferenceStatus.READY or next_ == RegionalAuditPreferenceStatus.STOPPED
            case RegionalAuditPreferenceStatus.READY:
                return next_ == RegionalAuditPreferenceStatus.STOPPED
            case RegionalAuditPreferenceStatus.DRAINING:
                match next_:
                    case RegionalAuditPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAuditPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional audit preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.window_days) * self.threshold, 2)

    def copy(self) -> RegionalAuditPreference:
        return RegionalAuditPreference(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            source=self.source,
            schema_version=self.schema_version,
            threshold=self.threshold,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_audit_preference(code: str, name: str) -> RegionalAuditPreference:
    """Starts a regional audit preference in status idle."""
    return RegionalAuditPreference(
        code=code,
        name=name,
        window_days=0,
        source="",
        schema_version=0,
        threshold=0.0,
        capacity=0,
        status=RegionalAuditPreferenceStatus.IDLE,
    )


class RegionalAuditPreferenceRule(Protocol):
    """A rule a regional audit preference must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAuditPreference) -> list[str]: ...


@dataclass
class RegionalAuditPreferenceSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalAuditPreference) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalAuditPreferenceNameLengthRule:
    max_length: int

    def check(self, item: RegionalAuditPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalAuditPreferenceThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalAuditPreference) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalAuditPreferenceValidator:
    """Runs every rule of a regional audit preference."""

    rules: list[RegionalAuditPreferenceRule]

    def validate(self, item: RegionalAuditPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalAuditPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAuditPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_audit_preference_validator() -> RegionalAuditPreferenceValidator:
    return RegionalAuditPreferenceValidator(
        rules=[RegionalAuditPreferenceSchemaVersionRangeRule(min=120, max=86400), RegionalAuditPreferenceNameLengthRule(max_length=120), RegionalAuditPreferenceThresholdRangeRule(min=0.2, max=2344.5)],
    )


class RegionalAuditPreferenceStore(Protocol):
    """Keeps regional audit preferences by code."""

    def find(self, code: str) -> RegionalAuditPreference | None: ...

    def save(self, item: RegionalAuditPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAuditPreference]: ...


@dataclass
class MemoryRegionalAuditPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAuditPreference]
    order: list[str]

    def find(self, code: str) -> RegionalAuditPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAuditPreference) -> None:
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

    def list(self) -> list[RegionalAuditPreference]:
        out: list[RegionalAuditPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_audit_preference_store() -> RegionalAuditPreferenceStore:
    return MemoryRegionalAuditPreferenceStore(items={}, order=[])


@dataclass
class CachedRegionalAuditPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAuditPreferenceStore
    entries: dict[str, RegionalAuditPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAuditPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAuditPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAuditPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAuditPreference]:
        return self.inner.list()


def new_cached_regional_audit_preference_store(
    inner: MemoryRegionalAuditPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RegionalAuditPreferenceStore:
    return CachedRegionalAuditPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAuditPreferenceQuery:
    """Selects regional audit preferences. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAuditPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAuditPreference]) -> list[RegionalAuditPreference]:
        matched: list[RegionalAuditPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_audit_preferences(
    store: RegionalAuditPreferenceStore,
    query: RegionalAuditPreferenceQuery,
) -> list[RegionalAuditPreference]:
    return query.apply(store.list())


class RegionalAuditPreferenceModifier(Protocol):
    """One step of the regional audit preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAuditPreference, value: float) -> float: ...


@dataclass
class PercentRegionalAuditPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalAuditPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalAuditPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalAuditPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalAuditPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalAuditPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalAuditPreferenceWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: RegionalAuditPreference, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingRegionalAuditPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAuditPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceRegionalAuditPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RegionalAuditPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalAuditPreferenceEngine:
    """Runs the regional audit preference steps in order and keeps a trace of each."""

    steps: list[RegionalAuditPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalAuditPreference) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[RegionalAuditPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_audit_preference_engine() -> RegionalAuditPreferenceEngine:
    return RegionalAuditPreferenceEngine(
        steps=[PercentRegionalAuditPreferenceAdjuster(percent=-1.6), CapRegionalAuditPreferenceAdjuster(cap=520.0), MinimumRegionalAuditPreferenceAdjuster(minimum=22.0), RegionalAuditPreferenceWindowDaysOffsetAdjuster(weight=1.2), RoundingRegionalAuditPreferenceAdjuster(step=5.0), SourceRegionalAuditPreferenceAdjuster(factors={"online": 1.37, "retail": 1.34})],
        trace=[],
        floor=4.5,
        ceiling=94028.0,
    )


@dataclass
class RegionalAuditPreferenceReport:
    """Totals of regional audit preferences by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_regional_audit_preference_report(
    title: str,
    items: list[RegionalAuditPreference],
    clock: Clock,
) -> RegionalAuditPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalAuditPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_audit_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_audit_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
