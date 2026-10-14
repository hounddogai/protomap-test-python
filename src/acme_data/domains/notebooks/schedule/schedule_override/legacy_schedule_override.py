"""Legacy schedule overrides: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.schedule_mapping.manual_schedule_draft import ManualScheduleDraft
from acme_data.domains.notebooks.schedule.schedule_mapping.weighted_schedule_allocation import (
    normalize_weighted_schedule_allocation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyScheduleOverrideStatus(StrEnum):
    """Where a legacy schedule override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyScheduleOverride:
    """The record of a legacy schedule override and its current status."""

    code: str
    title: str
    budget: float
    unit: str
    partition: str
    window_days: int
    freshness_hours: int
    region: str
    sequence: int
    schema_version: int
    column: str
    status: LegacyScheduleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleOverrideStatus) -> bool:
        match self.status:
            case LegacyScheduleOverrideStatus.OPEN:
                return next_ == LegacyScheduleOverrideStatus.RESOLVED
            case LegacyScheduleOverrideStatus.IN_REVIEW:
                match next_:
                    case LegacyScheduleOverrideStatus.REOPENED | LegacyScheduleOverrideStatus.ARCHIVED:
                        return True
                return False
            case LegacyScheduleOverrideStatus.RESOLVED:
                match next_:
                    case LegacyScheduleOverrideStatus.REOPENED | LegacyScheduleOverrideStatus.ARCHIVED:
                        return True
                return False
            case LegacyScheduleOverrideStatus.REOPENED:
                match next_:
                    case LegacyScheduleOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyScheduleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.sequence) * float(self.schema_version), 2)

    def copy(self) -> LegacyScheduleOverride:
        return LegacyScheduleOverride(
            code=self.code,
            title=self.title,
            budget=self.budget,
            unit=self.unit,
            partition=self.partition,
            window_days=self.window_days,
            freshness_hours=self.freshness_hours,
            region=self.region,
            sequence=self.sequence,
            schema_version=self.schema_version,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_schedule_override(code: str, title: str) -> LegacyScheduleOverride:
    """Starts a legacy schedule override in status open."""
    return LegacyScheduleOverride(
        code=code,
        title=title,
        budget=0.0,
        unit="",
        partition="",
        window_days=0,
        freshness_hours=0,
        region="",
        sequence=0,
        schema_version=0,
        column="",
        status=LegacyScheduleOverrideStatus.OPEN,
    )


class LegacyScheduleOverrideRule(Protocol):
    """A rule a legacy schedule override must pass. Check returns its problems, or none."""

    def check(self, item: LegacyScheduleOverride) -> list[str]: ...


@dataclass
class LegacyScheduleOverrideRequiredPartitionRule:
    message: str

    def check(self, item: LegacyScheduleOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleOverrideRequiredCodeRule:
    message: str

    def check(self, item: LegacyScheduleOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleOverrideUnitLengthRule:
    max_length: int

    def check(self, item: LegacyScheduleOverride) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyScheduleOverrideValidator:
    """Runs every rule of a legacy schedule override."""

    rules: list[LegacyScheduleOverrideRule]

    def validate(self, item: LegacyScheduleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyScheduleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyScheduleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schedule_override_validator() -> LegacyScheduleOverrideValidator:
    return LegacyScheduleOverrideValidator(
        rules=[LegacyScheduleOverrideRequiredPartitionRule(message="legacy schedule override needs this field"), LegacyScheduleOverrideRequiredCodeRule(message="legacy schedule override needs this field"), LegacyScheduleOverrideUnitLengthRule(max_length=120)],
    )


class LegacyScheduleOverrideStore(Protocol):
    """Keeps legacy schedule overrides by code."""

    def find(self, code: str) -> LegacyScheduleOverride | None: ...

    def save(self, item: LegacyScheduleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleOverride]: ...


@dataclass
class MemoryLegacyScheduleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleOverride]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleOverride) -> None:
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

    def list(self) -> list[LegacyScheduleOverride]:
        out: list[LegacyScheduleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_override_store() -> LegacyScheduleOverrideStore:
    return MemoryLegacyScheduleOverrideStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleOverrideStore
    entries: dict[str, LegacyScheduleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleOverride]:
        return self.inner.list()


def new_cached_legacy_schedule_override_store(
    inner: MemoryLegacyScheduleOverrideStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleOverrideStore:
    return CachedLegacyScheduleOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleOverrideQuery:
    """Selects legacy schedule overrides. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleOverride) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleOverride]) -> list[LegacyScheduleOverride]:
        matched: list[LegacyScheduleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_overrides(
    store: LegacyScheduleOverrideStore,
    query: LegacyScheduleOverrideQuery,
) -> list[LegacyScheduleOverride]:
    return query.apply(store.list())


class LegacyScheduleOverrideFactor(Protocol):
    """One step of the legacy schedule override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyScheduleOverride, value: float) -> float: ...


@dataclass
class MinimumLegacyScheduleOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyScheduleOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitLegacyScheduleOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LegacyScheduleOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyScheduleOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyScheduleOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyScheduleOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyScheduleOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyScheduleOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyScheduleOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyScheduleOverrideEngine:
    """Runs the legacy schedule override steps in order and keeps a trace of each."""

    steps: list[LegacyScheduleOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyScheduleOverride) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyScheduleOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_schedule_override_engine() -> LegacyScheduleOverrideEngine:
    return LegacyScheduleOverrideEngine(
        steps=[MinimumLegacyScheduleOverrideAdjuster(minimum=45.8), UnitLegacyScheduleOverrideAdjuster(factors={"retail": 1.38, "east": 1.0}), RoundingLegacyScheduleOverrideAdjuster(step=5.0), TieredLegacyScheduleOverrideAdjuster(bounds=[3011.0, 6451.0, 9197.0, 9313.0], rates=[1.04, 1.01, 0.9, 0.92]), CapLegacyScheduleOverrideAdjuster(cap=2154.0)],
        trace=[],
        floor=2.3,
        ceiling=70626.5,
    )


@dataclass
class LegacyScheduleOverrideView:
    """How screens and exports show a legacy schedule override."""

    code: str
    title: str
    budget: str
    unit: str
    partition: str
    window_days_text: str
    freshness_hours: str
    region_text: str
    sequence: str
    schema_version_text: str
    column_text: str
    status_label: str


def to_legacy_schedule_override_view(item: LegacyScheduleOverride) -> LegacyScheduleOverrideView:
    return LegacyScheduleOverrideView(
        code=item.code,
        title=item.title,
        budget=format(item.budget, ".2f"),
        unit=truncate(item.unit, 80),
        partition=item.partition,
        window_days_text=str(item.window_days),
        freshness_hours=str(item.freshness_hours),
        region_text=item.region,
        sequence=str(item.sequence),
        schema_version_text=str(item.schema_version),
        column_text=truncate(item.column, 64),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_schedule_override_views(items: list[LegacyScheduleOverride]) -> list[LegacyScheduleOverrideView]:
    views: list[LegacyScheduleOverrideView] = []
    for item in items:
        views.append(to_legacy_schedule_override_view(item))
    return views


def sum_legacy_schedule_override_view(view: LegacyScheduleOverrideView) -> float:
    parsed_budget = float(view.budget)
    parsed_window_days = int(view.window_days_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_budget + float(parsed_window_days) + float(parsed_freshness_hours)


@dataclass
class LegacyScheduleOverrideCoordinator:
    """Moves legacy schedule overrides through their life cycle and keeps a journal of what it did."""

    store: LegacyScheduleOverrideStore
    validator: LegacyScheduleOverrideValidator
    clock: Clock
    journal: list[str]
    engine: LegacyScheduleOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schedule override {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyScheduleOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schedule override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyScheduleOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy schedule override {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_schedule_override_coordinator(
    store: LegacyScheduleOverrideStore,
    clock: Clock,
) -> LegacyScheduleOverrideCoordinator:
    return LegacyScheduleOverrideCoordinator(
        store=store,
        validator=default_legacy_schedule_override_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_schedule_override_engine(),
    )


def merge_legacy_schedule_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_schedule_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-schedule-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_schedule_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_manual_schedule_drafts_for_override(items: list[ManualScheduleDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_schedule_overrides_from_draft(items: list[ManualScheduleDraft]) -> list[LegacyScheduleOverride]:
    out: list[LegacyScheduleOverride] = []
    for item in items:
        derived = new_legacy_schedule_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_legacy_schedule_override(item: LegacyScheduleOverride) -> str:
    return normalize_weighted_schedule_allocation_code(item.code)
