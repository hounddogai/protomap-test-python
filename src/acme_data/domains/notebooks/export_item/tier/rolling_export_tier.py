"""Rolling export tiers: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollingExportTierStatus(StrEnum):
    """Where a rolling export tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingExportTier:
    """The record of a rolling export tier and its current status."""

    code: str
    label: str
    floor_value: float
    segment: str
    threshold: float
    updated_at: int
    schema_version: int
    visible: bool
    row_count: int
    null_ratio: float
    status: RollingExportTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExportTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingExportTierStatus) -> bool:
        match self.status:
            case RollingExportTierStatus.REQUESTED:
                return next_ == RollingExportTierStatus.GRANTED or next_ == RollingExportTierStatus.EXPIRED
            case RollingExportTierStatus.GRANTED:
                return next_ == RollingExportTierStatus.REVOKED
            case RollingExportTierStatus.REVOKED:
                return next_ == RollingExportTierStatus.EXPIRED
        return False

    def move_to(self, next_: RollingExportTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling export tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(float(self.schema_version) - self.threshold, 2)

    def copy(self) -> RollingExportTier:
        return RollingExportTier(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            segment=self.segment,
            threshold=self.threshold,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            visible=self.visible,
            row_count=self.row_count,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_export_tier(code: str, label: str) -> RollingExportTier:
    """Starts a rolling export tier in status requested."""
    return RollingExportTier(
        code=code,
        label=label,
        floor_value=0.0,
        segment="",
        threshold=0.0,
        updated_at=0,
        schema_version=0,
        visible=False,
        row_count=0,
        null_ratio=0.0,
        status=RollingExportTierStatus.REQUESTED,
    )


class RollingExportTierRule(Protocol):
    """A rule a rolling export tier must pass. Check returns its problems, or none."""

    def check(self, item: RollingExportTier) -> list[str]: ...


@dataclass
class RollingExportTierLabelLengthRule:
    max_length: int

    def check(self, item: RollingExportTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExportTierRequiredCodeRule:
    message: str

    def check(self, item: RollingExportTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExportTierSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingExportTier) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingExportTierAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: RollingExportTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is too long"]
        return []


@dataclass
class RollingExportTierValidator:
    """Runs every rule of a rolling export tier."""

    rules: list[RollingExportTierRule]

    def validate(self, item: RollingExportTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingExportTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExportTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_export_tier_validator() -> RollingExportTierValidator:
    return RollingExportTierValidator(
        rules=[RollingExportTierLabelLengthRule(max_length=1000), RollingExportTierRequiredCodeRule(message="rolling export tier needs this field"), RollingExportTierSchemaVersionRangeRule(min=16, max=64), RollingExportTierAllowedSegmentRule(allowed=["batched", "primary", "seasonal"])],
    )


class RollingExportTierStore(Protocol):
    """Keeps rolling export tiers by code."""

    def find(self, code: str) -> RollingExportTier | None: ...

    def save(self, item: RollingExportTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExportTier]: ...


@dataclass
class MemoryRollingExportTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExportTier]
    order: list[str]

    def find(self, code: str) -> RollingExportTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExportTier) -> None:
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

    def list(self) -> list[RollingExportTier]:
        out: list[RollingExportTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_export_tier_store() -> RollingExportTierStore:
    return MemoryRollingExportTierStore(items={}, order=[])


@dataclass
class CachedRollingExportTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExportTierStore
    entries: dict[str, RollingExportTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExportTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExportTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExportTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExportTier]:
        return self.inner.list()


def new_cached_rolling_export_tier_store(
    inner: MemoryRollingExportTierStore,
    ttl: int,
    clock: Clock,
) -> RollingExportTierStore:
    return CachedRollingExportTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingExportTierQuery:
    """Selects rolling export tiers. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExportTier) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExportTier]) -> list[RollingExportTier]:
        matched: list[RollingExportTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_export_tiers(
    store: RollingExportTierStore,
    query: RollingExportTierQuery,
) -> list[RollingExportTier]:
    return query.apply(store.list())


class RollingExportTierModifier(Protocol):
    """One step of the rolling export tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExportTier, value: float) -> float: ...


@dataclass
class CapRollingExportTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingExportTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingExportTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingExportTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingExportTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExportTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentRollingExportTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollingExportTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingExportTierEngine:
    """Runs the rolling export tier steps in order and keeps a trace of each."""

    steps: list[RollingExportTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingExportTier) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[RollingExportTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_export_tier_engine() -> RollingExportTierEngine:
    return RollingExportTierEngine(
        steps=[CapRollingExportTierAdjuster(cap=1375.0), RoundingRollingExportTierAdjuster(step=0.25), PercentRollingExportTierAdjuster(percent=6.3), SegmentRollingExportTierAdjuster(factors={"online": 0.95, "north": 1.2, "west": 1.32})],
        trace=[],
        floor=2.7,
        ceiling=41318.8,
    )


@dataclass
class RollingExportTierView:
    """How screens and exports show a rolling export tier."""

    code: str
    label_text: str
    floor_value: str
    segment: str
    threshold: str
    updated_at: str
    schema_version: str
    visible: str
    row_count: str
    null_ratio_text: str
    status_label: str


def to_rolling_export_tier_view(item: RollingExportTier) -> RollingExportTierView:
    return RollingExportTierView(
        code=item.code,
        label_text=item.label,
        floor_value=format(item.floor_value, ".2f"),
        segment=item.segment,
        threshold=format(item.threshold, ".2f"),
        updated_at=str(item.updated_at),
        schema_version=str(item.schema_version),
        visible=f"{item.visible}",
        row_count=str(item.row_count),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_export_tier_views(items: list[RollingExportTier]) -> list[RollingExportTierView]:
    views: list[RollingExportTierView] = []
    for item in items:
        views.append(to_rolling_export_tier_view(item))
    return views


def sum_rolling_export_tier_view(view: RollingExportTierView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_threshold = float(view.threshold)
    parsed_updated_at = int(view.updated_at)
    return parsed_floor_value + parsed_threshold + float(parsed_updated_at)


@dataclass
class RollingExportTierManager:
    """Moves rolling export tiers through their life cycle and keeps a journal of what it did."""

    store: RollingExportTierStore
    validator: RollingExportTierValidator
    clock: Clock
    journal: list[str]
    engine: RollingExportTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling export tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingExportTierStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling export tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingExportTierStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling export tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_export_tier_manager(store: RollingExportTierStore, clock: Clock) -> RollingExportTierManager:
    return RollingExportTierManager(
        store=store,
        validator=default_rolling_export_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_export_tier_engine(),
    )


def rolling_export_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_export_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77334.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77334.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_export_tier(score: float) -> str:
    """Names the band a rolling export tier score falls in."""
    if score < 1.6:
        return "ok"
    if score < 29.5:
        return "medium"
    if score < 68.0:
        return "high"
    return "minimal"


def merge_rolling_export_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
