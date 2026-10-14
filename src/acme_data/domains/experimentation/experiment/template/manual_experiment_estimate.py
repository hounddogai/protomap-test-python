"""Manual experiment estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualExperimentEstimateStatus(StrEnum):
    """Where a manual experiment estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualExperimentEstimate:
    """A manual experiment estimate as the experiment team keeps it."""

    code: str
    label: str
    floor_value: float
    row_count: int
    archived: bool
    priority: int
    capacity: int
    channel: str
    revision: int
    owner_team: str
    status: ManualExperimentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExperimentEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualExperimentEstimateStatus) -> bool:
        match self.status:
            case ManualExperimentEstimateStatus.DRAFT:
                return next_ == ManualExperimentEstimateStatus.PENDING
            case ManualExperimentEstimateStatus.PENDING:
                return next_ == ManualExperimentEstimateStatus.ACTIVE
            case ManualExperimentEstimateStatus.ACTIVE:
                return next_ == ManualExperimentEstimateStatus.SUSPENDED or next_ == ManualExperimentEstimateStatus.CLOSED
            case ManualExperimentEstimateStatus.SUSPENDED:
                match next_:
                    case ManualExperimentEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExperimentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual experiment estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.capacity) + float(self.priority), 2)

    def copy(self) -> ManualExperimentEstimate:
        return ManualExperimentEstimate(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            row_count=self.row_count,
            archived=self.archived,
            priority=self.priority,
            capacity=self.capacity,
            channel=self.channel,
            revision=self.revision,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_experiment_estimate(code: str, label: str) -> ManualExperimentEstimate:
    """Starts a manual experiment estimate in status draft."""
    return ManualExperimentEstimate(
        code=code,
        label=label,
        floor_value=0.0,
        row_count=0,
        archived=False,
        priority=0,
        capacity=0,
        channel="",
        revision=0,
        owner_team="",
        status=ManualExperimentEstimateStatus.DRAFT,
    )


class ManualExperimentEstimateRule(Protocol):
    """A rule a manual experiment estimate must pass. Check returns its problems, or none."""

    def check(self, item: ManualExperimentEstimate) -> list[str]: ...


@dataclass
class ManualExperimentEstimateRequiredLabelRule:
    message: str

    def check(self, item: ManualExperimentEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExperimentEstimateChannelLengthRule:
    max_length: int

    def check(self, item: ManualExperimentEstimate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExperimentEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ManualExperimentEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualExperimentEstimateRequiredCodeRule:
    message: str

    def check(self, item: ManualExperimentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExperimentEstimateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ManualExperimentEstimate) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualExperimentEstimateValidator:
    """Runs every rule of a manual experiment estimate."""

    rules: list[ManualExperimentEstimateRule]

    def validate(self, item: ManualExperimentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualExperimentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExperimentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_experiment_estimate_validator() -> ManualExperimentEstimateValidator:
    return ManualExperimentEstimateValidator(
        rules=[ManualExperimentEstimateRequiredLabelRule(message="manual experiment estimate needs an entry"), ManualExperimentEstimateChannelLengthRule(max_length=3600), ManualExperimentEstimateCodePrefixRule(prefix="X"), ManualExperimentEstimateRequiredCodeRule(message="manual experiment estimate needs an entry"), ManualExperimentEstimateFloorValueRangeRule(min=9.5, max=959.9)],
    )


class ManualExperimentEstimateStore(Protocol):
    """Keeps manual experiment estimates by code."""

    def find(self, code: str) -> ManualExperimentEstimate | None: ...

    def save(self, item: ManualExperimentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExperimentEstimate]: ...


@dataclass
class MemoryManualExperimentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExperimentEstimate]
    order: list[str]

    def find(self, code: str) -> ManualExperimentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExperimentEstimate) -> None:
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

    def list(self) -> list[ManualExperimentEstimate]:
        out: list[ManualExperimentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_experiment_estimate_store() -> ManualExperimentEstimateStore:
    return MemoryManualExperimentEstimateStore(items={}, order=[])


@dataclass
class CachedManualExperimentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExperimentEstimateStore
    entries: dict[str, ManualExperimentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExperimentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExperimentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExperimentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExperimentEstimate]:
        return self.inner.list()


def new_cached_manual_experiment_estimate_store(
    inner: MemoryManualExperimentEstimateStore,
    ttl: int,
    clock: Clock,
) -> ManualExperimentEstimateStore:
    return CachedManualExperimentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExperimentEstimateQuery:
    """Selects manual experiment estimates. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExperimentEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExperimentEstimate]) -> list[ManualExperimentEstimate]:
        matched: list[ManualExperimentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_experiment_estimates(
    store: ManualExperimentEstimateStore,
    query: ManualExperimentEstimateQuery,
) -> list[ManualExperimentEstimate]:
    return query.apply(store.list())


class ManualExperimentEstimateModifier(Protocol):
    """One step of the manual experiment estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExperimentEstimate, value: float) -> float: ...


@dataclass
class ChannelManualExperimentEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ManualExperimentEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualExperimentEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualExperimentEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualExperimentEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExperimentEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualExperimentEstimateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ManualExperimentEstimate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class ManualExperimentEstimateEngine:
    """Runs the manual experiment estimate steps in order and keeps a trace of each."""

    steps: list[ManualExperimentEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualExperimentEstimate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ManualExperimentEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_experiment_estimate_engine() -> ManualExperimentEstimateEngine:
    return ManualExperimentEstimateEngine(
        steps=[ChannelManualExperimentEstimateAdjuster(factors={"east": 0.72}), TieredManualExperimentEstimateAdjuster(bounds=[6274.0, 9110.0, 9664.0], rates=[1.04, 1.09, 1.13]), MinimumManualExperimentEstimateAdjuster(minimum=14.9), ManualExperimentEstimateRowCountOffsetAdjuster(weight=1.38)],
        trace=[],
        floor=3.9,
        ceiling=73019.2,
    )


@dataclass
class ManualExperimentEstimateWorkflow:
    """Moves manual experiment estimates through their life cycle and keeps a journal of what it did."""

    store: ManualExperimentEstimateStore
    validator: ManualExperimentEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ManualExperimentEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual experiment estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExperimentEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual experiment estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExperimentEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual experiment estimate {code} not found")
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


def new_manual_experiment_estimate_workflow(
    store: ManualExperimentEstimateStore,
    clock: Clock,
) -> ManualExperimentEstimateWorkflow:
    return ManualExperimentEstimateWorkflow(
        store=store,
        validator=default_manual_experiment_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_experiment_estimate_engine(),
    )


def manual_experiment_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_experiment_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78099.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78099.0:
            break
        spent += amount
        accepted += 1
    return accepted
