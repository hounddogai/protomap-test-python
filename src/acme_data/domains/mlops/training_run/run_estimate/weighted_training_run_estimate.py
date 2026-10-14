"""Weighted training run estimates: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.metric.rolling_training_run_tier import RollingTrainingRunTier
from acme_data.domains.mlops.training_run.metric.training_run_record import classify_training_run_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedTrainingRunEstimateStatus(StrEnum):
    """Where a weighted training run estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedTrainingRunEstimate:
    """The record of a weighted training run estimate and its current status."""

    code: str
    name: str
    rate: float
    description: str
    limit: int
    status: WeightedTrainingRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTrainingRunEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedTrainingRunEstimateStatus) -> bool:
        match self.status:
            case WeightedTrainingRunEstimateStatus.PLANNED:
                return next_ == WeightedTrainingRunEstimateStatus.SCHEDULED
            case WeightedTrainingRunEstimateStatus.SCHEDULED:
                match next_:
                    case WeightedTrainingRunEstimateStatus.COMPLETED | WeightedTrainingRunEstimateStatus.CANCELLED:
                        return True
                return False
            case WeightedTrainingRunEstimateStatus.IN_PROGRESS:
                return next_ == WeightedTrainingRunEstimateStatus.COMPLETED or next_ == WeightedTrainingRunEstimateStatus.CANCELLED
            case WeightedTrainingRunEstimateStatus.COMPLETED:
                return next_ == WeightedTrainingRunEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedTrainingRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted training run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted training run estimate'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.rate * float(self.limit), 2)

    def copy(self) -> WeightedTrainingRunEstimate:
        return WeightedTrainingRunEstimate(
            code=self.code,
            name=self.name,
            rate=self.rate,
            description=self.description,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_training_run_estimate(code: str, name: str) -> WeightedTrainingRunEstimate:
    """Starts a weighted training run estimate in status planned."""
    return WeightedTrainingRunEstimate(
        code=code,
        name=name,
        rate=0.0,
        description="",
        limit=0,
        status=WeightedTrainingRunEstimateStatus.PLANNED,
    )


class WeightedTrainingRunEstimateRule(Protocol):
    """A rule a weighted training run estimate must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTrainingRunEstimate) -> list[str]: ...


@dataclass
class WeightedTrainingRunEstimateRequiredNameRule:
    message: str

    def check(self, item: WeightedTrainingRunEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTrainingRunEstimateRequiredCodeRule:
    message: str

    def check(self, item: WeightedTrainingRunEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTrainingRunEstimateLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTrainingRunEstimate) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTrainingRunEstimateAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedTrainingRunEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class WeightedTrainingRunEstimateValidator:
    """Runs every rule of a weighted training run estimate."""

    rules: list[WeightedTrainingRunEstimateRule]

    def validate(self, item: WeightedTrainingRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedTrainingRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTrainingRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_training_run_estimate_validator() -> WeightedTrainingRunEstimateValidator:
    return WeightedTrainingRunEstimateValidator(
        rules=[WeightedTrainingRunEstimateRequiredNameRule(message="weighted training run estimate needs this field"), WeightedTrainingRunEstimateRequiredCodeRule(message="weighted training run estimate needs an entry"), WeightedTrainingRunEstimateLimitRangeRule(min=120, max=255), WeightedTrainingRunEstimateAllowedNameRule(allowed=[])],
    )


class WeightedTrainingRunEstimateStore(Protocol):
    """Keeps weighted training run estimates by code."""

    def find(self, code: str) -> WeightedTrainingRunEstimate | None: ...

    def save(self, item: WeightedTrainingRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTrainingRunEstimate]: ...


@dataclass
class MemoryWeightedTrainingRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTrainingRunEstimate]
    order: list[str]

    def find(self, code: str) -> WeightedTrainingRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTrainingRunEstimate) -> None:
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

    def list(self) -> list[WeightedTrainingRunEstimate]:
        out: list[WeightedTrainingRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_training_run_estimate_store() -> WeightedTrainingRunEstimateStore:
    return MemoryWeightedTrainingRunEstimateStore(items={}, order=[])


@dataclass
class CachedWeightedTrainingRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTrainingRunEstimateStore
    entries: dict[str, WeightedTrainingRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTrainingRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTrainingRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTrainingRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTrainingRunEstimate]:
        return self.inner.list()


def new_cached_weighted_training_run_estimate_store(
    inner: MemoryWeightedTrainingRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> WeightedTrainingRunEstimateStore:
    return CachedWeightedTrainingRunEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTrainingRunEstimateQuery:
    """Selects weighted training run estimates. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTrainingRunEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTrainingRunEstimate]) -> list[WeightedTrainingRunEstimate]:
        matched: list[WeightedTrainingRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_training_run_estimates(
    store: WeightedTrainingRunEstimateStore,
    query: WeightedTrainingRunEstimateQuery,
) -> list[WeightedTrainingRunEstimate]:
    return query.apply(store.list())


class WeightedTrainingRunEstimateModifier(Protocol):
    """One step of the weighted training run estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTrainingRunEstimate, value: float) -> float: ...


@dataclass
class PercentWeightedTrainingRunEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedTrainingRunEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameWeightedTrainingRunEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedTrainingRunEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedWeightedTrainingRunEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedTrainingRunEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedTrainingRunEstimateLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: WeightedTrainingRunEstimate, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class MinimumWeightedTrainingRunEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedTrainingRunEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedTrainingRunEstimateEngine:
    """Runs the weighted training run estimate steps in order and keeps a trace of each."""

    steps: list[WeightedTrainingRunEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedTrainingRunEstimate) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedTrainingRunEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_training_run_estimate_engine(flags: Registry) -> WeightedTrainingRunEstimateEngine:
    return WeightedTrainingRunEstimateEngine(
        steps=[PercentWeightedTrainingRunEstimateAdjuster(percent=8.7), NameWeightedTrainingRunEstimateAdjuster(factors={"central": 1.37}), FlaggedWeightedTrainingRunEstimateAdjuster(flags=flags, flag="weighted-training-run-estimate-capped", percent=-8.1), WeightedTrainingRunEstimateLimitOffsetAdjuster(weight=0.13), MinimumWeightedTrainingRunEstimateAdjuster(minimum=28.0)],
        trace=[],
        floor=0.0,
        ceiling=52539.0,
    )


@dataclass
class WeightedTrainingRunEstimateView:
    """How screens and exports show a weighted training run estimate."""

    code_text: str
    name: str
    rate_text: str
    description: str
    limit_text: str
    status_label: str


def to_weighted_training_run_estimate_view(item: WeightedTrainingRunEstimate) -> WeightedTrainingRunEstimateView:
    return WeightedTrainingRunEstimateView(
        code_text=item.code,
        name=item.name,
        rate_text=format(item.rate, ".2f"),
        description=item.description,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_training_run_estimate_views(
    items: list[WeightedTrainingRunEstimate],
) -> list[WeightedTrainingRunEstimateView]:
    views: list[WeightedTrainingRunEstimateView] = []
    for item in items:
        views.append(to_weighted_training_run_estimate_view(item))
    return views


def sum_weighted_training_run_estimate_view(view: WeightedTrainingRunEstimateView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_limit = int(view.limit_text)
    return parsed_rate + float(parsed_limit)


@dataclass
class WeightedTrainingRunEstimateDesk:
    """Moves weighted training run estimates through their life cycle and keeps a journal of what it did."""

    store: WeightedTrainingRunEstimateStore
    validator: WeightedTrainingRunEstimateValidator
    clock: Clock
    journal: list[str]
    engine: WeightedTrainingRunEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted training run estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedTrainingRunEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted training run estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedTrainingRunEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted training run estimate {code} not found")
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


def new_weighted_training_run_estimate_desk(
    store: WeightedTrainingRunEstimateStore,
    clock: Clock,
    flags: Registry,
) -> WeightedTrainingRunEstimateDesk:
    return WeightedTrainingRunEstimateDesk(
        store=store,
        validator=default_weighted_training_run_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_training_run_estimate_engine(flags),
    )


def weighted_training_run_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_training_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-training-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_training_run_tiers_for_estimate(items: list[RollingTrainingRunTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_weighted_training_run_estimates_from_tier(
    items: list[RollingTrainingRunTier],
) -> list[WeightedTrainingRunEstimate]:
    out: list[WeightedTrainingRunEstimate] = []
    for item in items:
        derived = new_weighted_training_run_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_weighted_training_run_estimate(item: WeightedTrainingRunEstimate) -> str:
    return classify_training_run_record(item.weighted_value())
