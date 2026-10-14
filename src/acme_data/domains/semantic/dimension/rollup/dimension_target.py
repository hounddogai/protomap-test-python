"""Dimension targets: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.forecast.measure_forecast import MeasureForecast, measure_forecast_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DimensionTargetStatus(StrEnum):
    """Where a dimension target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionTarget:
    """A dimension target as the dimension team keeps it."""

    code: str
    name: str
    ratio: float
    starts_at: int
    rate: float
    locale: str
    discount: float
    status: DimensionTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionTargetStatus) -> bool:
        match self.status:
            case DimensionTargetStatus.REQUESTED:
                return next_ == DimensionTargetStatus.GRANTED or next_ == DimensionTargetStatus.REVOKED
            case DimensionTargetStatus.GRANTED:
                return next_ == DimensionTargetStatus.REVOKED or next_ == DimensionTargetStatus.EXPIRED
            case DimensionTargetStatus.REVOKED:
                return next_ == DimensionTargetStatus.EXPIRED
        return False

    def move_to(self, next_: DimensionTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.discount - self.ratio, 2)

    def copy(self) -> DimensionTarget:
        return DimensionTarget(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            starts_at=self.starts_at,
            rate=self.rate,
            locale=self.locale,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_dimension_target(code: str, name: str) -> DimensionTarget:
    """Starts a dimension target in status requested."""
    return DimensionTarget(
        code=code,
        name=name,
        ratio=0.0,
        starts_at=0,
        rate=0.0,
        locale="",
        discount=0.0,
        status=DimensionTargetStatus.REQUESTED,
    )


class DimensionTargetRule(Protocol):
    """A rule a dimension target must pass. Check returns its problems, or none."""

    def check(self, item: DimensionTarget) -> list[str]: ...


@dataclass
class DimensionTargetLocaleLengthRule:
    max_length: int

    def check(self, item: DimensionTarget) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionTargetCodePrefixRule:
    prefix: str

    def check(self, item: DimensionTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionTargetCodeLengthRule:
    max_length: int

    def check(self, item: DimensionTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionTargetValidator:
    """Runs every rule of a dimension target."""

    rules: list[DimensionTargetRule]

    def validate(self, item: DimensionTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_target_validator() -> DimensionTargetValidator:
    return DimensionTargetValidator(
        rules=[DimensionTargetLocaleLengthRule(max_length=120), DimensionTargetCodePrefixRule(prefix="X"), DimensionTargetCodeLengthRule(max_length=255)],
    )


class DimensionTargetStore(Protocol):
    """Keeps dimension targets by code."""

    def find(self, code: str) -> DimensionTarget | None: ...

    def save(self, item: DimensionTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionTarget]: ...


@dataclass
class MemoryDimensionTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionTarget]
    order: list[str]

    def find(self, code: str) -> DimensionTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionTarget) -> None:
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

    def list(self) -> list[DimensionTarget]:
        out: list[DimensionTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_target_store() -> DimensionTargetStore:
    return MemoryDimensionTargetStore(items={}, order=[])


@dataclass
class CachedDimensionTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionTargetStore
    entries: dict[str, DimensionTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionTarget]:
        return self.inner.list()


def new_cached_dimension_target_store(
    inner: MemoryDimensionTargetStore,
    ttl: int,
    clock: Clock,
) -> DimensionTargetStore:
    return CachedDimensionTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionTargetQuery:
    """Selects dimension targets. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionTarget]) -> list[DimensionTarget]:
        matched: list[DimensionTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_targets(store: DimensionTargetStore, query: DimensionTargetQuery) -> list[DimensionTarget]:
    return query.apply(store.list())


class DimensionTargetModifier(Protocol):
    """One step of the dimension target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionTarget, value: float) -> float: ...


@dataclass
class FlaggedDimensionTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDimensionTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDimensionTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DimensionTargetDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: DimensionTarget, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class DimensionTargetEngine:
    """Runs the dimension target steps in order and keeps a trace of each."""

    steps: list[DimensionTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionTarget) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DimensionTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_target_engine(flags: Registry) -> DimensionTargetEngine:
    return DimensionTargetEngine(
        steps=[FlaggedDimensionTargetAdjuster(flags=flags, flag="dimension-target-capped", percent=-7.8), RoundingDimensionTargetAdjuster(step=5.0), PercentDimensionTargetAdjuster(percent=12.8), CapDimensionTargetAdjuster(cap=9135.0), DimensionTargetDiscountOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=2.7,
        ceiling=39262.8,
    )


@dataclass
class DimensionTargetView:
    """How screens and exports show a dimension target."""

    code: str
    name: str
    ratio: str
    starts_at: str
    rate: str
    locale: str
    discount: str
    status_label: str


def to_dimension_target_view(item: DimensionTarget) -> DimensionTargetView:
    return DimensionTargetView(
        code=truncate(item.code, 120),
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        starts_at=str(item.starts_at),
        rate=format(item.rate, ".2f"),
        locale=truncate(item.locale, 120),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_target_views(items: list[DimensionTarget]) -> list[DimensionTargetView]:
    views: list[DimensionTargetView] = []
    for item in items:
        views.append(to_dimension_target_view(item))
    return views


def sum_dimension_target_view(view: DimensionTargetView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_starts_at = int(view.starts_at)
    parsed_rate = float(view.rate)
    return parsed_ratio + float(parsed_starts_at) + parsed_rate


@dataclass
class DimensionTargetService:
    """Moves dimension targets through their life cycle and keeps a journal of what it did."""

    store: DimensionTargetStore
    validator: DimensionTargetValidator
    clock: Clock
    journal: list[str]
    engine: DimensionTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension target {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionTargetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionTargetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension target {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dimension_target_service(
    store: DimensionTargetStore,
    clock: Clock,
    flags: Registry,
) -> DimensionTargetService:
    return DimensionTargetService(
        store=store,
        validator=default_dimension_target_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_target_engine(flags),
    )


def dimension_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_dimension_target(score: float) -> str:
    """Names the band a dimension target score falls in."""
    if score < 26.4:
        return "elevated"
    if score < 31.4:
        return "high"
    return "watch"


def summarize_measure_forecasts_for_target(items: list[MeasureForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_dimension_targets_from_forecast(items: list[MeasureForecast]) -> list[DimensionTarget]:
    out: list[DimensionTarget] = []
    for item in items:
        derived = new_dimension_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_dimension_target(item: DimensionTarget) -> str:
    return measure_forecast_bucket(item.weighted_exposure())
