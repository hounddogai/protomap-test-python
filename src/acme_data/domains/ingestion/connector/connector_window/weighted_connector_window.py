"""Weighted connector windows: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.adaptive_throttle_adjustment.default_throttle_adjustment import (
    DefaultThrottleAdjustment,
    default_throttle_adjustment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedConnectorWindowStatus(StrEnum):
    """Where a weighted connector window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedConnectorWindow:
    """A weighted connector window. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    model_id: str
    country: str
    category: str
    notes: str
    maximum: float
    region: str
    status: WeightedConnectorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConnectorWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedConnectorWindowStatus) -> bool:
        match self.status:
            case WeightedConnectorWindowStatus.PLANNED:
                match next_:
                    case WeightedConnectorWindowStatus.IN_PROGRESS | WeightedConnectorWindowStatus.CANCELLED:
                        return True
                return False
            case WeightedConnectorWindowStatus.SCHEDULED:
                match next_:
                    case WeightedConnectorWindowStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedConnectorWindowStatus.IN_PROGRESS:
                match next_:
                    case WeightedConnectorWindowStatus.COMPLETED:
                        return True
                return False
            case WeightedConnectorWindowStatus.COMPLETED:
                return next_ == WeightedConnectorWindowStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedConnectorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted connector window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> WeightedConnectorWindow:
        return WeightedConnectorWindow(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            model_id=self.model_id,
            country=self.country,
            category=self.category,
            notes=self.notes,
            maximum=self.maximum,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_connector_window(code: str, name: str) -> WeightedConnectorWindow:
    """Starts a weighted connector window in status planned."""
    return WeightedConnectorWindow(
        code=code,
        name=name,
        owner_team="",
        model_id="",
        country="",
        category="",
        notes="",
        maximum=0.0,
        region="",
        status=WeightedConnectorWindowStatus.PLANNED,
    )


class WeightedConnectorWindowRule(Protocol):
    """A rule a weighted connector window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConnectorWindow) -> list[str]: ...


@dataclass
class WeightedConnectorWindowRequiredNameRule:
    message: str

    def check(self, item: WeightedConnectorWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedConnectorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class WeightedConnectorWindowMaximumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedConnectorWindow) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConnectorWindowValidator:
    """Runs every rule of a weighted connector window."""

    rules: list[WeightedConnectorWindowRule]

    def validate(self, item: WeightedConnectorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedConnectorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConnectorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_connector_window_validator() -> WeightedConnectorWindowValidator:
    return WeightedConnectorWindowValidator(
        rules=[WeightedConnectorWindowRequiredNameRule(message="weighted connector window needs a value"), WeightedConnectorWindowAllowedCodeRule(allowed=["weighted", "capped"]), WeightedConnectorWindowMaximumRangeRule(min=2.5, max=4426.4)],
    )


class WeightedConnectorWindowStore(Protocol):
    """Keeps weighted connector windows by code."""

    def find(self, code: str) -> WeightedConnectorWindow | None: ...

    def save(self, item: WeightedConnectorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConnectorWindow]: ...


@dataclass
class MemoryWeightedConnectorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConnectorWindow]
    order: list[str]

    def find(self, code: str) -> WeightedConnectorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConnectorWindow) -> None:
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

    def list(self) -> list[WeightedConnectorWindow]:
        out: list[WeightedConnectorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_connector_window_store() -> WeightedConnectorWindowStore:
    return MemoryWeightedConnectorWindowStore(items={}, order=[])


@dataclass
class CachedWeightedConnectorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConnectorWindowStore
    entries: dict[str, WeightedConnectorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConnectorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConnectorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConnectorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConnectorWindow]:
        return self.inner.list()


def new_cached_weighted_connector_window_store(
    inner: MemoryWeightedConnectorWindowStore,
    ttl: int,
    clock: Clock,
) -> WeightedConnectorWindowStore:
    return CachedWeightedConnectorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConnectorWindowQuery:
    """Selects weighted connector windows. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConnectorWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConnectorWindow]) -> list[WeightedConnectorWindow]:
        matched: list[WeightedConnectorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_connector_windows(
    store: WeightedConnectorWindowStore,
    query: WeightedConnectorWindowQuery,
) -> list[WeightedConnectorWindow]:
    return query.apply(store.list())


class WeightedConnectorWindowStep(Protocol):
    """One step of the weighted connector window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConnectorWindow, value: float) -> float: ...


@dataclass
class MinimumWeightedConnectorWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConnectorWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedConnectorWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConnectorWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedConnectorWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConnectorWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamWeightedConnectorWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: WeightedConnectorWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedConnectorWindowEngine:
    """Runs the weighted connector window steps in order and keeps a trace of each."""

    steps: list[WeightedConnectorWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedConnectorWindow) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedConnectorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_connector_window_engine(flags: Registry) -> WeightedConnectorWindowEngine:
    return WeightedConnectorWindowEngine(
        steps=[MinimumWeightedConnectorWindowAdjuster(minimum=2.6), FlaggedWeightedConnectorWindowAdjuster(flags=flags, flag="weighted-connector-window-seasonal", percent=7.3), RoundingWeightedConnectorWindowAdjuster(step=0.25), OwnerTeamWeightedConnectorWindowAdjuster(factors={"retail": 0.87, "east": 1.32, "west": 1.03})],
        trace=[],
        floor=4.8,
        ceiling=94909.4,
    )


@dataclass
class WeightedConnectorWindowCoordinator:
    """Moves weighted connector windows through their life cycle and keeps a journal of what it did."""

    store: WeightedConnectorWindowStore
    validator: WeightedConnectorWindowValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConnectorWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector window {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConnectorWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConnectorWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector window {code} not found")
        result = self.engine.price(item)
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


def new_weighted_connector_window_coordinator(
    store: WeightedConnectorWindowStore,
    clock: Clock,
    flags: Registry,
) -> WeightedConnectorWindowCoordinator:
    return WeightedConnectorWindowCoordinator(
        store=store,
        validator=default_weighted_connector_window_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_connector_window_engine(flags),
    )


def weighted_connector_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_weighted_connector_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_connector_window(score: float) -> str:
    """Names the band a weighted connector window score falls in."""
    if score < 23.0:
        return "low"
    if score < 91.1:
        return "high"
    return "ok"


def summarize_default_throttle_adjustments_for_window(items: list[DefaultThrottleAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_weighted_connector_windows_from_adjustment(
    items: list[DefaultThrottleAdjustment],
) -> list[WeightedConnectorWindow]:
    out: list[WeightedConnectorWindow] = []
    for item in items:
        derived = new_weighted_connector_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_weighted_connector_window(item: WeightedConnectorWindow) -> float:
    return default_throttle_adjustment_weight(6, True)
