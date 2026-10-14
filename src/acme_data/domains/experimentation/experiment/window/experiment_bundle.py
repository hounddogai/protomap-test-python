"""Experiment bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentBundleStatus(StrEnum):
    """Where a experiment bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExperimentBundle:
    """A experiment bundle as the experiment team keeps it."""

    code: str
    name: str
    model_id: str
    discount: float
    partition: str
    floor_value: float
    approved: bool
    contact_email: str
    ratio: float
    status: ExperimentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExperimentBundleStatus) -> bool:
        match self.status:
            case ExperimentBundleStatus.DRAFT:
                match next_:
                    case ExperimentBundleStatus.ACTIVE:
                        return True
                return False
            case ExperimentBundleStatus.PENDING:
                match next_:
                    case ExperimentBundleStatus.SUSPENDED | ExperimentBundleStatus.CLOSED:
                        return True
                return False
            case ExperimentBundleStatus.ACTIVE:
                return next_ == ExperimentBundleStatus.CLOSED
            case ExperimentBundleStatus.SUSPENDED:
                return next_ == ExperimentBundleStatus.CLOSED
        return False

    def move_to(self, next_: ExperimentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(self.floor_value * self.discount, 2)

    def copy(self) -> ExperimentBundle:
        return ExperimentBundle(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            discount=self.discount,
            partition=self.partition,
            floor_value=self.floor_value,
            approved=self.approved,
            contact_email=self.contact_email,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_bundle(code: str, name: str) -> ExperimentBundle:
    """Starts a experiment bundle in status draft."""
    return ExperimentBundle(
        code=code,
        name=name,
        model_id="",
        discount=0.0,
        partition="",
        floor_value=0.0,
        approved=False,
        contact_email="",
        ratio=0.0,
        status=ExperimentBundleStatus.DRAFT,
    )


class ExperimentBundleRule(Protocol):
    """A rule a experiment bundle must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentBundle) -> list[str]: ...


@dataclass
class ExperimentBundlePartitionLengthRule:
    max_length: int

    def check(self, item: ExperimentBundle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentBundleRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentBundle) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentBundleRequiredPartitionRule:
    message: str

    def check(self, item: ExperimentBundle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBundleValidator:
    """Runs every rule of a experiment bundle."""

    rules: list[ExperimentBundleRule]

    def validate(self, item: ExperimentBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_bundle_validator() -> ExperimentBundleValidator:
    return ExperimentBundleValidator(
        rules=[ExperimentBundlePartitionLengthRule(max_length=16), ExperimentBundleRatioRangeRule(min=5.3, max=2310.1), ExperimentBundleRequiredPartitionRule(message="experiment bundle needs a value")],
    )


class ExperimentBundleStore(Protocol):
    """Keeps experiment bundles by code."""

    def find(self, code: str) -> ExperimentBundle | None: ...

    def save(self, item: ExperimentBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentBundle]: ...


@dataclass
class MemoryExperimentBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentBundle]
    order: list[str]

    def find(self, code: str) -> ExperimentBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentBundle) -> None:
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

    def list(self) -> list[ExperimentBundle]:
        out: list[ExperimentBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_bundle_store() -> ExperimentBundleStore:
    return MemoryExperimentBundleStore(items={}, order=[])


@dataclass
class CachedExperimentBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentBundleStore
    entries: dict[str, ExperimentBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentBundle]:
        return self.inner.list()


def new_cached_experiment_bundle_store(
    inner: MemoryExperimentBundleStore,
    ttl: int,
    clock: Clock,
) -> ExperimentBundleStore:
    return CachedExperimentBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentBundleQuery:
    """Selects experiment bundles. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentBundle]) -> list[ExperimentBundle]:
        matched: list[ExperimentBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_bundles(store: ExperimentBundleStore, query: ExperimentBundleQuery) -> list[ExperimentBundle]:
    return query.apply(store.list())


class ExperimentBundleFactor(Protocol):
    """One step of the experiment bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentBundle, value: float) -> float: ...


@dataclass
class RoundingExperimentBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExperimentBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExperimentBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentBundleDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ExperimentBundle, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class ExperimentBundleEngine:
    """Runs the experiment bundle steps in order and keeps a trace of each."""

    steps: list[ExperimentBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentBundle) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ExperimentBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_bundle_engine() -> ExperimentBundleEngine:
    return ExperimentBundleEngine(
        steps=[RoundingExperimentBundleAdjuster(step=1.0), TieredExperimentBundleAdjuster(bounds=[1761.0, 9353.0], rates=[0.84, 0.97]), PercentExperimentBundleAdjuster(percent=12.7), ExperimentBundleDiscountOffsetAdjuster(weight=1.99)],
        trace=[],
        floor=3.9,
        ceiling=38717.4,
    )


@dataclass
class ExperimentBundleView:
    """How screens and exports show a experiment bundle."""

    code: str
    name: str
    model_id: str
    discount: str
    partition_text: str
    floor_value: str
    approved: str
    contact_email_text: str
    ratio: str
    status_label: str


def to_experiment_bundle_view(item: ExperimentBundle) -> ExperimentBundleView:
    return ExperimentBundleView(
        code=item.code,
        name=item.name,
        model_id=item.model_id,
        discount=format(item.discount, ".2f"),
        partition_text=truncate(item.partition, 120),
        floor_value=format(item.floor_value, ".2f"),
        approved=f"{item.approved}",
        contact_email_text=item.contact_email,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_bundle_views(items: list[ExperimentBundle]) -> list[ExperimentBundleView]:
    views: list[ExperimentBundleView] = []
    for item in items:
        views.append(to_experiment_bundle_view(item))
    return views


def sum_experiment_bundle_view(view: ExperimentBundleView) -> float:
    parsed_discount = float(view.discount)
    parsed_floor_value = float(view.floor_value)
    parsed_ratio = float(view.ratio)
    return parsed_discount + parsed_floor_value + parsed_ratio


@dataclass
class ExperimentBundleCoordinator:
    """Moves experiment bundles through their life cycle and keeps a journal of what it did."""

    store: ExperimentBundleStore
    validator: ExperimentBundleValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentBundleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentBundleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_experiment_bundle_coordinator(store: ExperimentBundleStore, clock: Clock) -> ExperimentBundleCoordinator:
    return ExperimentBundleCoordinator(
        store=store,
        validator=default_experiment_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_bundle_engine(),
    )


def experiment_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_experiment_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_experiment_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
