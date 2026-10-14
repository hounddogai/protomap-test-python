"""Lenient metric bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientMetricBundleStatus(StrEnum):
    """Where a lenient metric bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientMetricBundle:
    """A lenient metric bundle. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    created_at: int
    partition: str
    notes: str
    unit: str
    status: LenientMetricBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMetricBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientMetricBundleStatus) -> bool:
        match self.status:
            case LenientMetricBundleStatus.IDLE:
                return next_ == LenientMetricBundleStatus.STOPPED
            case LenientMetricBundleStatus.WARMING:
                return next_ == LenientMetricBundleStatus.STOPPED
            case LenientMetricBundleStatus.READY:
                match next_:
                    case LenientMetricBundleStatus.DRAINING | LenientMetricBundleStatus.STOPPED:
                        return True
                return False
            case LenientMetricBundleStatus.DRAINING:
                match next_:
                    case LenientMetricBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMetricBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient metric bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient metric bundle'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.created_at) - self.drift, 2)

    def copy(self) -> LenientMetricBundle:
        return LenientMetricBundle(
            code=self.code,
            name=self.name,
            drift=self.drift,
            created_at=self.created_at,
            partition=self.partition,
            notes=self.notes,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_metric_bundle(code: str, name: str) -> LenientMetricBundle:
    """Starts a lenient metric bundle in status idle."""
    return LenientMetricBundle(
        code=code,
        name=name,
        drift=0.0,
        created_at=0,
        partition="",
        notes="",
        unit="",
        status=LenientMetricBundleStatus.IDLE,
    )


class LenientMetricBundleRule(Protocol):
    """A rule a lenient metric bundle must pass. Check returns its problems, or none."""

    def check(self, item: LenientMetricBundle) -> list[str]: ...


@dataclass
class LenientMetricBundleRequiredCodeRule:
    message: str

    def check(self, item: LenientMetricBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMetricBundleCodeLengthRule:
    max_length: int

    def check(self, item: LenientMetricBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMetricBundleRequiredNotesRule:
    message: str

    def check(self, item: LenientMetricBundle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMetricBundleValidator:
    """Runs every rule of a lenient metric bundle."""

    rules: list[LenientMetricBundleRule]

    def validate(self, item: LenientMetricBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMetricBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMetricBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_metric_bundle_validator() -> LenientMetricBundleValidator:
    return LenientMetricBundleValidator(
        rules=[LenientMetricBundleRequiredCodeRule(message="lenient metric bundle needs a value"), LenientMetricBundleCodeLengthRule(max_length=86400), LenientMetricBundleRequiredNotesRule(message="lenient metric bundle needs an entry")],
    )


class LenientMetricBundleStore(Protocol):
    """Keeps lenient metric bundles by code."""

    def find(self, code: str) -> LenientMetricBundle | None: ...

    def save(self, item: LenientMetricBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMetricBundle]: ...


@dataclass
class MemoryLenientMetricBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMetricBundle]
    order: list[str]

    def find(self, code: str) -> LenientMetricBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMetricBundle) -> None:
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

    def list(self) -> list[LenientMetricBundle]:
        out: list[LenientMetricBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_metric_bundle_store() -> LenientMetricBundleStore:
    return MemoryLenientMetricBundleStore(items={}, order=[])


@dataclass
class CachedLenientMetricBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMetricBundleStore
    entries: dict[str, LenientMetricBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMetricBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMetricBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMetricBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMetricBundle]:
        return self.inner.list()


def new_cached_lenient_metric_bundle_store(
    inner: MemoryLenientMetricBundleStore,
    ttl: int,
    clock: Clock,
) -> LenientMetricBundleStore:
    return CachedLenientMetricBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMetricBundleQuery:
    """Selects lenient metric bundles. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMetricBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMetricBundle]) -> list[LenientMetricBundle]:
        matched: list[LenientMetricBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_metric_bundles(
    store: LenientMetricBundleStore,
    query: LenientMetricBundleQuery,
) -> list[LenientMetricBundle]:
    return query.apply(store.list())


class LenientMetricBundleStep(Protocol):
    """One step of the lenient metric bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMetricBundle, value: float) -> float: ...


@dataclass
class CapLenientMetricBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientMetricBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientMetricBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientMetricBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientMetricBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientMetricBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientMetricBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientMetricBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientMetricBundleEngine:
    """Runs the lenient metric bundle steps in order and keeps a trace of each."""

    steps: list[LenientMetricBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientMetricBundle) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[LenientMetricBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_metric_bundle_engine(flags: Registry) -> LenientMetricBundleEngine:
    return LenientMetricBundleEngine(
        steps=[CapLenientMetricBundleAdjuster(cap=48794.0), FlaggedLenientMetricBundleAdjuster(flags=flags, flag="lenient-metric-bundle-fallback", percent=-2.3), PercentLenientMetricBundleAdjuster(percent=-23.2), MinimumLenientMetricBundleAdjuster(minimum=43.9)],
        trace=[],
        floor=5.0,
        ceiling=54057.8,
    )


@dataclass
class LenientMetricBundleView:
    """How screens and exports show a lenient metric bundle."""

    code: str
    name_text: str
    drift_text: str
    created_at: str
    partition: str
    notes: str
    unit_text: str
    status_label: str


def to_lenient_metric_bundle_view(item: LenientMetricBundle) -> LenientMetricBundleView:
    return LenientMetricBundleView(
        code=item.code,
        name_text=item.name,
        drift_text=format(item.drift, ".2f"),
        created_at=str(item.created_at),
        partition=truncate(item.partition, 40),
        notes=item.notes,
        unit_text=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_metric_bundle_views(items: list[LenientMetricBundle]) -> list[LenientMetricBundleView]:
    views: list[LenientMetricBundleView] = []
    for item in items:
        views.append(to_lenient_metric_bundle_view(item))
    return views


def sum_lenient_metric_bundle_view(view: LenientMetricBundleView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_created_at = int(view.created_at)
    return parsed_drift + float(parsed_created_at)


@dataclass
class LenientMetricBundleDesk:
    """Moves lenient metric bundles through their life cycle and keeps a journal of what it did."""

    store: LenientMetricBundleStore
    validator: LenientMetricBundleValidator
    clock: Clock
    journal: list[str]
    engine: LenientMetricBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient metric bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMetricBundleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient metric bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMetricBundleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient metric bundle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_metric_bundle_desk(
    store: LenientMetricBundleStore,
    clock: Clock,
    flags: Registry,
) -> LenientMetricBundleDesk:
    return LenientMetricBundleDesk(
        store=store,
        validator=default_lenient_metric_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_metric_bundle_engine(flags),
    )


def probe_lenient_metric_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-metric-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_metric_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_metric_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
