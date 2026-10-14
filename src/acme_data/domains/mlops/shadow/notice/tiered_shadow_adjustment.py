"""Tiered shadow adjustments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredShadowAdjustmentStatus(StrEnum):
    """Where a tiered shadow adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredShadowAdjustment:
    """A tiered shadow adjustment as the shadow team keeps it."""

    code: str
    name: str
    segment: str
    source: str
    minimum: float
    grace_days: int
    dataset_id: str
    timezone: str
    region: str
    maximum: float
    freshness_hours: int
    status: TieredShadowAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredShadowAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredShadowAdjustmentStatus) -> bool:
        match self.status:
            case TieredShadowAdjustmentStatus.IDLE:
                return next_ == TieredShadowAdjustmentStatus.DRAINING
            case TieredShadowAdjustmentStatus.WARMING:
                return next_ == TieredShadowAdjustmentStatus.READY or next_ == TieredShadowAdjustmentStatus.DRAINING
            case TieredShadowAdjustmentStatus.READY:
                match next_:
                    case TieredShadowAdjustmentStatus.DRAINING | TieredShadowAdjustmentStatus.STOPPED:
                        return True
                return False
            case TieredShadowAdjustmentStatus.DRAINING:
                return next_ == TieredShadowAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: TieredShadowAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered shadow adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered shadow adjustment'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.maximum - float(self.grace_days), 2)

    def copy(self) -> TieredShadowAdjustment:
        return TieredShadowAdjustment(
            code=self.code,
            name=self.name,
            segment=self.segment,
            source=self.source,
            minimum=self.minimum,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            region=self.region,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_shadow_adjustment(code: str, name: str) -> TieredShadowAdjustment:
    """Starts a tiered shadow adjustment in status idle."""
    return TieredShadowAdjustment(
        code=code,
        name=name,
        segment="",
        source="",
        minimum=0.0,
        grace_days=0,
        dataset_id="",
        timezone="",
        region="",
        maximum=0.0,
        freshness_hours=0,
        status=TieredShadowAdjustmentStatus.IDLE,
    )


class TieredShadowAdjustmentRule(Protocol):
    """A rule a tiered shadow adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredShadowAdjustment) -> list[str]: ...


@dataclass
class TieredShadowAdjustmentRequiredNameRule:
    message: str

    def check(self, item: TieredShadowAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowAdjustmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredShadowAdjustment) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TieredShadowAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: TieredShadowAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowAdjustmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TieredShadowAdjustment) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class TieredShadowAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: TieredShadowAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class TieredShadowAdjustmentValidator:
    """Runs every rule of a tiered shadow adjustment."""

    rules: list[TieredShadowAdjustmentRule]

    def validate(self, item: TieredShadowAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredShadowAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredShadowAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_shadow_adjustment_validator() -> TieredShadowAdjustmentValidator:
    return TieredShadowAdjustmentValidator(
        rules=[TieredShadowAdjustmentRequiredNameRule(message="tiered shadow adjustment needs this field"), TieredShadowAdjustmentGraceDaysRangeRule(min=3600, max=86400), TieredShadowAdjustmentRequiredCodeRule(message="tiered shadow adjustment needs this field"), TieredShadowAdjustmentFreshnessHoursRangeRule(min=120, max=3600), TieredShadowAdjustmentAllowedNameRule(allowed=["scheduled"])],
    )


class TieredShadowAdjustmentStore(Protocol):
    """Keeps tiered shadow adjustments by code."""

    def find(self, code: str) -> TieredShadowAdjustment | None: ...

    def save(self, item: TieredShadowAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredShadowAdjustment]: ...


@dataclass
class MemoryTieredShadowAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredShadowAdjustment]
    order: list[str]

    def find(self, code: str) -> TieredShadowAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredShadowAdjustment) -> None:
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

    def list(self) -> list[TieredShadowAdjustment]:
        out: list[TieredShadowAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_shadow_adjustment_store() -> TieredShadowAdjustmentStore:
    return MemoryTieredShadowAdjustmentStore(items={}, order=[])


@dataclass
class CachedTieredShadowAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredShadowAdjustmentStore
    entries: dict[str, TieredShadowAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredShadowAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredShadowAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredShadowAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredShadowAdjustment]:
        return self.inner.list()


def new_cached_tiered_shadow_adjustment_store(
    inner: MemoryTieredShadowAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TieredShadowAdjustmentStore:
    return CachedTieredShadowAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredShadowAdjustmentQuery:
    """Selects tiered shadow adjustments. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredShadowAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredShadowAdjustment]) -> list[TieredShadowAdjustment]:
        matched: list[TieredShadowAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_shadow_adjustments(
    store: TieredShadowAdjustmentStore,
    query: TieredShadowAdjustmentQuery,
) -> list[TieredShadowAdjustment]:
    return query.apply(store.list())


class TieredShadowAdjustmentFactor(Protocol):
    """One step of the tiered shadow adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredShadowAdjustment, value: float) -> float: ...


@dataclass
class TieredShadowAdjustmentMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: TieredShadowAdjustment, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumTieredShadowAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredShadowAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentTieredShadowAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredShadowAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredShadowAdjustmentEngine:
    """Runs the tiered shadow adjustment steps in order and keeps a trace of each."""

    steps: list[TieredShadowAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredShadowAdjustment) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredShadowAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_shadow_adjustment_engine() -> TieredShadowAdjustmentEngine:
    return TieredShadowAdjustmentEngine(
        steps=[TieredShadowAdjustmentMinimumOffsetAdjuster(weight=0.87), MinimumTieredShadowAdjustmentAdjuster(minimum=31.9), SegmentTieredShadowAdjustmentAdjuster(factors={"online": 0.94})],
        trace=[],
        floor=4.5,
        ceiling=5664.7,
    )


@dataclass
class TieredShadowAdjustmentView:
    """How screens and exports show a tiered shadow adjustment."""

    code: str
    name: str
    segment_text: str
    source_text: str
    minimum: str
    grace_days: str
    dataset_id_text: str
    timezone: str
    region: str
    maximum: str
    freshness_hours: str
    status_label: str


def to_tiered_shadow_adjustment_view(item: TieredShadowAdjustment) -> TieredShadowAdjustmentView:
    return TieredShadowAdjustmentView(
        code=item.code,
        name=item.name,
        segment_text=truncate(item.segment, 80),
        source_text=truncate(item.source, 64),
        minimum=format(item.minimum, ".2f"),
        grace_days=str(item.grace_days),
        dataset_id_text=truncate(item.dataset_id, 80),
        timezone=item.timezone,
        region=truncate(item.region, 80),
        maximum=format(item.maximum, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_shadow_adjustment_views(items: list[TieredShadowAdjustment]) -> list[TieredShadowAdjustmentView]:
    views: list[TieredShadowAdjustmentView] = []
    for item in items:
        views.append(to_tiered_shadow_adjustment_view(item))
    return views


def sum_tiered_shadow_adjustment_view(view: TieredShadowAdjustmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_grace_days = int(view.grace_days)
    parsed_maximum = float(view.maximum)
    return parsed_minimum + float(parsed_grace_days) + parsed_maximum


@dataclass
class TieredShadowAdjustmentService:
    """Moves tiered shadow adjustments through their life cycle and keeps a journal of what it did."""

    store: TieredShadowAdjustmentStore
    validator: TieredShadowAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: TieredShadowAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered shadow adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredShadowAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered shadow adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredShadowAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered shadow adjustment {code} not found")
        result = self.engine.run(item)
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


def new_tiered_shadow_adjustment_service(
    store: TieredShadowAdjustmentStore,
    clock: Clock,
) -> TieredShadowAdjustmentService:
    return TieredShadowAdjustmentService(
        store=store,
        validator=default_tiered_shadow_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_shadow_adjustment_engine(),
    )


def tiered_shadow_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_shadow_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-shadow-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_shadow_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
