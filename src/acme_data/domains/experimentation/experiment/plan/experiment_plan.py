"""Experiment plans: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.score.exposure_cycle import exposure_cycle_weight
from acme_data.domains.experimentation.exposure.score.exposure_exception import ExposureException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExperimentPlanStatus(StrEnum):
    """Where a experiment plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentPlan:
    """The record of a experiment plan and its current status."""

    code: str
    name: str
    margin: float
    batch_size: int
    category: str
    label: str
    locale: str
    currency: str
    region: str
    status: ExperimentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentPlanStatus) -> bool:
        match self.status:
            case ExperimentPlanStatus.NEW:
                return next_ == ExperimentPlanStatus.QUEUED or next_ == ExperimentPlanStatus.RUNNING
            case ExperimentPlanStatus.QUEUED:
                return next_ == ExperimentPlanStatus.RUNNING or next_ == ExperimentPlanStatus.FAILED
            case ExperimentPlanStatus.RUNNING:
                return next_ == ExperimentPlanStatus.DONE
            case ExperimentPlanStatus.DONE:
                return next_ == ExperimentPlanStatus.FAILED
        return False

    def move_to(self, next_: ExperimentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.batch_size) + self.margin, 2)

    def copy(self) -> ExperimentPlan:
        return ExperimentPlan(
            code=self.code,
            name=self.name,
            margin=self.margin,
            batch_size=self.batch_size,
            category=self.category,
            label=self.label,
            locale=self.locale,
            currency=self.currency,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_experiment_plan(code: str, name: str) -> ExperimentPlan:
    """Starts a experiment plan in status new."""
    return ExperimentPlan(
        code=code,
        name=name,
        margin=0.0,
        batch_size=0,
        category="",
        label="",
        locale="",
        currency="",
        region="",
        status=ExperimentPlanStatus.NEW,
    )


class ExperimentPlanRule(Protocol):
    """A rule a experiment plan must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentPlan) -> list[str]: ...


@dataclass
class ExperimentPlanLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentPlan) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ExperimentPlanRequiredCategoryRule:
    message: str

    def check(self, item: ExperimentPlan) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentPlanNameLengthRule:
    max_length: int

    def check(self, item: ExperimentPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPlanCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPlanCategoryLengthRule:
    max_length: int

    def check(self, item: ExperimentPlan) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentPlanValidator:
    """Runs every rule of a experiment plan."""

    rules: list[ExperimentPlanRule]

    def validate(self, item: ExperimentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_plan_validator() -> ExperimentPlanValidator:
    return ExperimentPlanValidator(
        rules=[ExperimentPlanLabelLengthRule(max_length=32), ExperimentPlanBatchSizeRangeRule(min=64, max=3600), ExperimentPlanRequiredCategoryRule(message="experiment plan needs a value"), ExperimentPlanNameLengthRule(max_length=3600), ExperimentPlanCodeLengthRule(max_length=32), ExperimentPlanCategoryLengthRule(max_length=120)],
    )


class ExperimentPlanStore(Protocol):
    """Keeps experiment plans by code."""

    def find(self, code: str) -> ExperimentPlan | None: ...

    def save(self, item: ExperimentPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentPlan]: ...


@dataclass
class MemoryExperimentPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentPlan]
    order: list[str]

    def find(self, code: str) -> ExperimentPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentPlan) -> None:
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

    def list(self) -> list[ExperimentPlan]:
        out: list[ExperimentPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_plan_store() -> ExperimentPlanStore:
    return MemoryExperimentPlanStore(items={}, order=[])


@dataclass
class CachedExperimentPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentPlanStore
    entries: dict[str, ExperimentPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentPlan]:
        return self.inner.list()


def new_cached_experiment_plan_store(
    inner: MemoryExperimentPlanStore,
    ttl: int,
    clock: Clock,
) -> ExperimentPlanStore:
    return CachedExperimentPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentPlanQuery:
    """Selects experiment plans. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentPlan) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentPlan]) -> list[ExperimentPlan]:
        matched: list[ExperimentPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_plans(store: ExperimentPlanStore, query: ExperimentPlanQuery) -> list[ExperimentPlan]:
    return query.apply(store.list())


class ExperimentPlanStep(Protocol):
    """One step of the experiment plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentPlan, value: float) -> float: ...


@dataclass
class ExperimentPlanBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ExperimentPlan, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CategoryExperimentPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ExperimentPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExperimentPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExperimentPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExperimentPlanEngine:
    """Runs the experiment plan steps in order and keeps a trace of each."""

    steps: list[ExperimentPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentPlan) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_plan_engine(flags: Registry) -> ExperimentPlanEngine:
    return ExperimentPlanEngine(
        steps=[ExperimentPlanBatchSizeOffsetAdjuster(weight=0.69), CategoryExperimentPlanAdjuster(factors={"east": 0.93, "online": 0.88}), FlaggedExperimentPlanAdjuster(flags=flags, flag="experiment-plan-adaptive", percent=-2.0), TieredExperimentPlanAdjuster(bounds=[3398.0, 3700.0, 8538.0], rates=[0.92, 1.1, 0.85])],
        trace=[],
        floor=3.0,
        ceiling=4238.5,
    )


@dataclass
class ExperimentPlanWorkflow:
    """Moves experiment plans through their life cycle and keeps a journal of what it did."""

    store: ExperimentPlanStore
    validator: ExperimentPlanValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment plan {code} not found")
        result = self.engine.evaluate(item)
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


def new_experiment_plan_workflow(
    store: ExperimentPlanStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentPlanWorkflow:
    return ExperimentPlanWorkflow(
        store=store,
        validator=default_experiment_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_plan_engine(flags),
    )


def experiment_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_experiment_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_experiment_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def experiment_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_exposure_exceptions_for_plan(items: list[ExposureException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_experiment_plans_from_exception(items: list[ExposureException]) -> list[ExperimentPlan]:
    out: list[ExperimentPlan] = []
    for item in items:
        derived = new_experiment_plan(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_experiment_plan(item: ExperimentPlan) -> float:
    return exposure_cycle_weight(7, True)
