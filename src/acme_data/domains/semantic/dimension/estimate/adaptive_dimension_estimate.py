"""Adaptive dimension estimates: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.score.lenient_join_path_assignment import LenientJoinPathAssignment
from acme_data.domains.semantic.join_path.score.seasonal_join_path_threshold import (
    normalize_seasonal_join_path_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveDimensionEstimateStatus(StrEnum):
    """Where a adaptive dimension estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveDimensionEstimate:
    """A adaptive dimension estimate as the dimension team keeps it."""

    code: str
    name: str
    duration_minutes: int
    sample_rate: float
    owner_id: str
    maximum: float
    archived: bool
    budget: float
    status: AdaptiveDimensionEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDimensionEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDimensionEstimateStatus) -> bool:
        match self.status:
            case AdaptiveDimensionEstimateStatus.IDLE:
                match next_:
                    case AdaptiveDimensionEstimateStatus.WARMING | AdaptiveDimensionEstimateStatus.READY:
                        return True
                return False
            case AdaptiveDimensionEstimateStatus.WARMING:
                match next_:
                    case AdaptiveDimensionEstimateStatus.DRAINING | AdaptiveDimensionEstimateStatus.STOPPED:
                        return True
                return False
            case AdaptiveDimensionEstimateStatus.READY:
                return next_ == AdaptiveDimensionEstimateStatus.STOPPED
            case AdaptiveDimensionEstimateStatus.DRAINING:
                return next_ == AdaptiveDimensionEstimateStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveDimensionEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dimension estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(self.maximum * float(self.duration_minutes), 2)

    def copy(self) -> AdaptiveDimensionEstimate:
        return AdaptiveDimensionEstimate(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            maximum=self.maximum,
            archived=self.archived,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_dimension_estimate(code: str, name: str) -> AdaptiveDimensionEstimate:
    """Starts a adaptive dimension estimate in status idle."""
    return AdaptiveDimensionEstimate(
        code=code,
        name=name,
        duration_minutes=0,
        sample_rate=0.0,
        owner_id="",
        maximum=0.0,
        archived=False,
        budget=0.0,
        status=AdaptiveDimensionEstimateStatus.IDLE,
    )


class AdaptiveDimensionEstimateRule(Protocol):
    """A rule a adaptive dimension estimate must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDimensionEstimate) -> list[str]: ...


@dataclass
class AdaptiveDimensionEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDimensionEstimate) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDimensionEstimateRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDimensionEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDimensionEstimateArchivedGuardRule:
    limit: int

    def check(self, item: AdaptiveDimensionEstimate) -> list[str]:
        if item.archived and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while archived"]
        return []


@dataclass
class AdaptiveDimensionEstimateValidator:
    """Runs every rule of a adaptive dimension estimate."""

    rules: list[AdaptiveDimensionEstimateRule]

    def validate(self, item: AdaptiveDimensionEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDimensionEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDimensionEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dimension_estimate_validator() -> AdaptiveDimensionEstimateValidator:
    return AdaptiveDimensionEstimateValidator(
        rules=[AdaptiveDimensionEstimateSampleRateRangeRule(min=4.7, max=4639.7), AdaptiveDimensionEstimateRequiredCodeRule(message="adaptive dimension estimate needs an entry"), AdaptiveDimensionEstimateArchivedGuardRule(limit=16)],
    )


class AdaptiveDimensionEstimateStore(Protocol):
    """Keeps adaptive dimension estimates by code."""

    def find(self, code: str) -> AdaptiveDimensionEstimate | None: ...

    def save(self, item: AdaptiveDimensionEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDimensionEstimate]: ...


@dataclass
class MemoryAdaptiveDimensionEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDimensionEstimate]
    order: list[str]

    def find(self, code: str) -> AdaptiveDimensionEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDimensionEstimate) -> None:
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

    def list(self) -> list[AdaptiveDimensionEstimate]:
        out: list[AdaptiveDimensionEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dimension_estimate_store() -> AdaptiveDimensionEstimateStore:
    return MemoryAdaptiveDimensionEstimateStore(items={}, order=[])


@dataclass
class CachedAdaptiveDimensionEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDimensionEstimateStore
    entries: dict[str, AdaptiveDimensionEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDimensionEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDimensionEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDimensionEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDimensionEstimate]:
        return self.inner.list()


def new_cached_adaptive_dimension_estimate_store(
    inner: MemoryAdaptiveDimensionEstimateStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDimensionEstimateStore:
    return CachedAdaptiveDimensionEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDimensionEstimateQuery:
    """Selects adaptive dimension estimates. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDimensionEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDimensionEstimate]) -> list[AdaptiveDimensionEstimate]:
        matched: list[AdaptiveDimensionEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dimension_estimates(
    store: AdaptiveDimensionEstimateStore,
    query: AdaptiveDimensionEstimateQuery,
) -> list[AdaptiveDimensionEstimate]:
    return query.apply(store.list())


class AdaptiveDimensionEstimateAdjuster(Protocol):
    """One step of the adaptive dimension estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDimensionEstimate, value: float) -> float: ...


@dataclass
class CapAdaptiveDimensionEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDimensionEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveDimensionEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDimensionEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveDimensionEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDimensionEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveDimensionEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDimensionEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveDimensionEstimateEngine:
    """Runs the adaptive dimension estimate steps in order and keeps a trace of each."""

    steps: list[AdaptiveDimensionEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveDimensionEstimate) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDimensionEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_dimension_estimate_engine() -> AdaptiveDimensionEstimateEngine:
    return AdaptiveDimensionEstimateEngine(
        steps=[CapAdaptiveDimensionEstimateAdjuster(cap=45724.0), PercentAdaptiveDimensionEstimateAdjuster(percent=9.4), TieredAdaptiveDimensionEstimateAdjuster(bounds=[940.0, 3249.0], rates=[1.11, 0.95]), RoundingAdaptiveDimensionEstimateAdjuster(step=0.1)],
        trace=[],
        floor=0.4,
        ceiling=38384.7,
    )


@dataclass
class AdaptiveDimensionEstimateView:
    """How screens and exports show a adaptive dimension estimate."""

    code_text: str
    name: str
    duration_minutes: str
    sample_rate: str
    owner_id_text: str
    maximum: str
    archived_text: str
    budget: str
    status_label: str


def to_adaptive_dimension_estimate_view(item: AdaptiveDimensionEstimate) -> AdaptiveDimensionEstimateView:
    return AdaptiveDimensionEstimateView(
        code_text=truncate(item.code, 80),
        name=item.name,
        duration_minutes=str(item.duration_minutes),
        sample_rate=format(item.sample_rate, ".2f"),
        owner_id_text=item.owner_id,
        maximum=format(item.maximum, ".2f"),
        archived_text=f"{item.archived}",
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_dimension_estimate_views(
    items: list[AdaptiveDimensionEstimate],
) -> list[AdaptiveDimensionEstimateView]:
    views: list[AdaptiveDimensionEstimateView] = []
    for item in items:
        views.append(to_adaptive_dimension_estimate_view(item))
    return views


def sum_adaptive_dimension_estimate_view(view: AdaptiveDimensionEstimateView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sample_rate = float(view.sample_rate)
    parsed_maximum = float(view.maximum)
    return float(parsed_duration_minutes) + parsed_sample_rate + parsed_maximum


@dataclass
class AdaptiveDimensionEstimateService:
    """Moves adaptive dimension estimates through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDimensionEstimateStore
    validator: AdaptiveDimensionEstimateValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDimensionEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDimensionEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDimensionEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dimension estimate {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_dimension_estimate_service(
    store: AdaptiveDimensionEstimateStore,
    clock: Clock,
) -> AdaptiveDimensionEstimateService:
    return AdaptiveDimensionEstimateService(
        store=store,
        validator=default_adaptive_dimension_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_dimension_estimate_engine(),
    )


def probe_adaptive_dimension_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-dimension-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_dimension_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_dimension_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63394.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63394.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_join_path_assignments_for_estimate(
    items: list[LenientJoinPathAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_adaptive_dimension_estimates_from_assignment(
    items: list[LenientJoinPathAssignment],
) -> list[AdaptiveDimensionEstimate]:
    out: list[AdaptiveDimensionEstimate] = []
    for item in items:
        derived = new_adaptive_dimension_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_adaptive_dimension_estimate(item: AdaptiveDimensionEstimate) -> str:
    return normalize_seasonal_join_path_threshold_code(item.code)
