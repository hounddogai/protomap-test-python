"""Default throttle bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.milestone.capped_throttle_milestone import (
    CappedThrottleMilestone,
    capped_throttle_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DefaultThrottleBundleStatus(StrEnum):
    """Where a default throttle bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultThrottleBundle:
    """A default throttle bundle. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    bytes_scanned: int
    quantity: int
    discount: float
    external_ref: str
    owner_team: str
    limit: int
    approved: bool
    status: DefaultThrottleBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleBundleStatus) -> bool:
        match self.status:
            case DefaultThrottleBundleStatus.IDLE:
                match next_:
                    case DefaultThrottleBundleStatus.WARMING | DefaultThrottleBundleStatus.STOPPED:
                        return True
                return False
            case DefaultThrottleBundleStatus.WARMING:
                return next_ == DefaultThrottleBundleStatus.DRAINING or next_ == DefaultThrottleBundleStatus.STOPPED
            case DefaultThrottleBundleStatus.READY:
                return next_ == DefaultThrottleBundleStatus.DRAINING or next_ == DefaultThrottleBundleStatus.STOPPED
            case DefaultThrottleBundleStatus.DRAINING:
                match next_:
                    case DefaultThrottleBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultThrottleBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.quantity) + float(self.bytes_scanned), 2)

    def copy(self) -> DefaultThrottleBundle:
        return DefaultThrottleBundle(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            bytes_scanned=self.bytes_scanned,
            quantity=self.quantity,
            discount=self.discount,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            limit=self.limit,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_throttle_bundle(code: str, label: str) -> DefaultThrottleBundle:
    """Starts a default throttle bundle in status idle."""
    return DefaultThrottleBundle(
        code=code,
        label=label,
        minimum=0.0,
        bytes_scanned=0,
        quantity=0,
        discount=0.0,
        external_ref="",
        owner_team="",
        limit=0,
        approved=False,
        status=DefaultThrottleBundleStatus.IDLE,
    )


class DefaultThrottleBundleRule(Protocol):
    """A rule a default throttle bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottleBundle) -> list[str]: ...


@dataclass
class DefaultThrottleBundleLabelLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleBundleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultThrottleBundle) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultThrottleBundleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultThrottleBundle) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultThrottleBundleValidator:
    """Runs every rule of a default throttle bundle."""

    rules: list[DefaultThrottleBundleRule]

    def validate(self, item: DefaultThrottleBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultThrottleBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottleBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_bundle_validator() -> DefaultThrottleBundleValidator:
    return DefaultThrottleBundleValidator(
        rules=[DefaultThrottleBundleLabelLengthRule(max_length=1000), DefaultThrottleBundleMinimumRangeRule(min=1.5, max=3101.1), DefaultThrottleBundleDiscountRangeRule(min=9.5, max=3978.0)],
    )


class DefaultThrottleBundleStore(Protocol):
    """Keeps default throttle bundles by code."""

    def find(self, code: str) -> DefaultThrottleBundle | None: ...

    def save(self, item: DefaultThrottleBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottleBundle]: ...


@dataclass
class MemoryDefaultThrottleBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottleBundle]
    order: list[str]

    def find(self, code: str) -> DefaultThrottleBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottleBundle) -> None:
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

    def list(self) -> list[DefaultThrottleBundle]:
        out: list[DefaultThrottleBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_bundle_store() -> DefaultThrottleBundleStore:
    return MemoryDefaultThrottleBundleStore(items={}, order=[])


@dataclass
class CachedDefaultThrottleBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottleBundleStore
    entries: dict[str, DefaultThrottleBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottleBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottleBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottleBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottleBundle]:
        return self.inner.list()


def new_cached_default_throttle_bundle_store(
    inner: MemoryDefaultThrottleBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottleBundleStore:
    return CachedDefaultThrottleBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottleBundleQuery:
    """Selects default throttle bundles. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottleBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottleBundle]) -> list[DefaultThrottleBundle]:
        matched: list[DefaultThrottleBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_bundles(
    store: DefaultThrottleBundleStore,
    query: DefaultThrottleBundleQuery,
) -> list[DefaultThrottleBundle]:
    return query.apply(store.list())


class DefaultThrottleBundleModifier(Protocol):
    """One step of the default throttle bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float: ...


@dataclass
class RoundingDefaultThrottleBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultThrottleBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultThrottleBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultThrottleBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultThrottleBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultThrottleBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultThrottleBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultThrottleBundleEngine:
    """Runs the default throttle bundle steps in order and keeps a trace of each."""

    steps: list[DefaultThrottleBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultThrottleBundle) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[DefaultThrottleBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_throttle_bundle_engine(flags: Registry) -> DefaultThrottleBundleEngine:
    return DefaultThrottleBundleEngine(
        steps=[RoundingDefaultThrottleBundleAdjuster(step=5.0), MinimumDefaultThrottleBundleAdjuster(minimum=18.5), CapDefaultThrottleBundleAdjuster(cap=12547.0), FlaggedDefaultThrottleBundleAdjuster(flags=flags, flag="default-throttle-bundle-batched", percent=9.7), PercentDefaultThrottleBundleAdjuster(percent=-9.6), TieredDefaultThrottleBundleAdjuster(bounds=[4972.0, 6968.0], rates=[1.17, 0.99])],
        trace=[],
        floor=1.4,
        ceiling=7164.6,
    )


@dataclass
class DefaultThrottleBundleView:
    """How screens and exports show a default throttle bundle."""

    code: str
    label_text: str
    minimum_text: str
    bytes_scanned: str
    quantity: str
    discount: str
    external_ref: str
    owner_team: str
    limit_text: str
    approved: str
    status_label: str


def to_default_throttle_bundle_view(item: DefaultThrottleBundle) -> DefaultThrottleBundleView:
    return DefaultThrottleBundleView(
        code=truncate(item.code, 120),
        label_text=item.label,
        minimum_text=format(item.minimum, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        quantity=str(item.quantity),
        discount=format(item.discount, ".2f"),
        external_ref=item.external_ref,
        owner_team=truncate(item.owner_team, 80),
        limit_text=str(item.limit),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_default_throttle_bundle_views(items: list[DefaultThrottleBundle]) -> list[DefaultThrottleBundleView]:
    views: list[DefaultThrottleBundleView] = []
    for item in items:
        views.append(to_default_throttle_bundle_view(item))
    return views


def sum_default_throttle_bundle_view(view: DefaultThrottleBundleView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_quantity = int(view.quantity)
    return parsed_minimum + float(parsed_bytes_scanned) + float(parsed_quantity)


@dataclass
class DefaultThrottleBundleCoordinator:
    """Moves default throttle bundles through their life cycle and keeps a journal of what it did."""

    store: DefaultThrottleBundleStore
    validator: DefaultThrottleBundleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultThrottleBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultThrottleBundleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultThrottleBundleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle bundle {code} not found")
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


def new_default_throttle_bundle_coordinator(
    store: DefaultThrottleBundleStore,
    clock: Clock,
    flags: Registry,
) -> DefaultThrottleBundleCoordinator:
    return DefaultThrottleBundleCoordinator(
        store=store,
        validator=default_default_throttle_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_default_throttle_bundle_engine(flags),
    )


def default_throttle_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def default_throttle_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21755.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21755.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_throttle_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_throttle_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_throttle_milestones_for_bundle(items: list[CappedThrottleMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_throttle_bundles_from_milestone(
    items: list[CappedThrottleMilestone],
) -> list[DefaultThrottleBundle]:
    out: list[DefaultThrottleBundle] = []
    for item in items:
        derived = new_default_throttle_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_default_throttle_bundle(item: DefaultThrottleBundle) -> str:
    return capped_throttle_milestone_bucket(item.weighted_value())
