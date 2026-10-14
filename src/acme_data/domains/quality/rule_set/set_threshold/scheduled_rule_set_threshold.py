"""Scheduled rule set thresholds: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledRuleSetThresholdStatus(StrEnum):
    """Where a scheduled rule set threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledRuleSetThreshold:
    """A scheduled rule set threshold. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    budget: float
    quantity: int
    status: ScheduledRuleSetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRuleSetThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRuleSetThresholdStatus) -> bool:
        match self.status:
            case ScheduledRuleSetThresholdStatus.IDLE:
                match next_:
                    case ScheduledRuleSetThresholdStatus.STOPPED:
                        return True
                return False
            case ScheduledRuleSetThresholdStatus.WARMING:
                return next_ == ScheduledRuleSetThresholdStatus.READY or next_ == ScheduledRuleSetThresholdStatus.STOPPED
            case ScheduledRuleSetThresholdStatus.READY:
                return next_ == ScheduledRuleSetThresholdStatus.STOPPED
            case ScheduledRuleSetThresholdStatus.DRAINING:
                match next_:
                    case ScheduledRuleSetThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRuleSetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rule set threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_volume(self) -> float:
        return round(float(self.quantity) + self.budget, 2)

    def copy(self) -> ScheduledRuleSetThreshold:
        return ScheduledRuleSetThreshold(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            budget=self.budget,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_rule_set_threshold(code: str, name: str) -> ScheduledRuleSetThreshold:
    """Starts a scheduled rule set threshold in status idle."""
    return ScheduledRuleSetThreshold(
        code=code,
        name=name,
        model_id="",
        budget=0.0,
        quantity=0,
        status=ScheduledRuleSetThresholdStatus.IDLE,
    )


class ScheduledRuleSetThresholdRule(Protocol):
    """A rule a scheduled rule set threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRuleSetThreshold) -> list[str]: ...


@dataclass
class ScheduledRuleSetThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledRuleSetThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledRuleSetThresholdRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledRuleSetThreshold) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRuleSetThresholdModelIdLengthRule:
    max_length: int

    def check(self, item: ScheduledRuleSetThreshold) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledRuleSetThresholdBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledRuleSetThreshold) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledRuleSetThresholdValidator:
    """Runs every rule of a scheduled rule set threshold."""

    rules: list[ScheduledRuleSetThresholdRule]

    def validate(self, item: ScheduledRuleSetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledRuleSetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRuleSetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rule_set_threshold_validator() -> ScheduledRuleSetThresholdValidator:
    return ScheduledRuleSetThresholdValidator(
        rules=[ScheduledRuleSetThresholdCodePrefixRule(prefix="REF"), ScheduledRuleSetThresholdRequiredModelIdRule(message="scheduled rule set threshold needs a value"), ScheduledRuleSetThresholdModelIdLengthRule(max_length=120), ScheduledRuleSetThresholdBudgetRangeRule(min=8.5, max=571.0)],
    )


class ScheduledRuleSetThresholdStore(Protocol):
    """Keeps scheduled rule set thresholds by code."""

    def find(self, code: str) -> ScheduledRuleSetThreshold | None: ...

    def save(self, item: ScheduledRuleSetThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRuleSetThreshold]: ...


@dataclass
class MemoryScheduledRuleSetThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRuleSetThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledRuleSetThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRuleSetThreshold) -> None:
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

    def list(self) -> list[ScheduledRuleSetThreshold]:
        out: list[ScheduledRuleSetThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_rule_set_threshold_store() -> ScheduledRuleSetThresholdStore:
    return MemoryScheduledRuleSetThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledRuleSetThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRuleSetThresholdStore
    entries: dict[str, ScheduledRuleSetThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRuleSetThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRuleSetThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRuleSetThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRuleSetThreshold]:
        return self.inner.list()


def new_cached_scheduled_rule_set_threshold_store(
    inner: MemoryScheduledRuleSetThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRuleSetThresholdStore:
    return CachedScheduledRuleSetThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRuleSetThresholdQuery:
    """Selects scheduled rule set thresholds. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRuleSetThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRuleSetThreshold]) -> list[ScheduledRuleSetThreshold]:
        matched: list[ScheduledRuleSetThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_rule_set_thresholds(
    store: ScheduledRuleSetThresholdStore,
    query: ScheduledRuleSetThresholdQuery,
) -> list[ScheduledRuleSetThreshold]:
    return query.apply(store.list())


class ScheduledRuleSetThresholdFactor(Protocol):
    """One step of the scheduled rule set threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRuleSetThreshold, value: float) -> float: ...


@dataclass
class PercentScheduledRuleSetThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledRuleSetThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledRuleSetThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledRuleSetThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledRuleSetThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledRuleSetThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledRuleSetThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledRuleSetThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameScheduledRuleSetThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledRuleSetThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledRuleSetThresholdEngine:
    """Runs the scheduled rule set threshold steps in order and keeps a trace of each."""

    steps: list[ScheduledRuleSetThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledRuleSetThreshold) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledRuleSetThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_rule_set_threshold_engine() -> ScheduledRuleSetThresholdEngine:
    return ScheduledRuleSetThresholdEngine(
        steps=[PercentScheduledRuleSetThresholdAdjuster(percent=-6.7), CapScheduledRuleSetThresholdAdjuster(cap=24787.0), TieredScheduledRuleSetThresholdAdjuster(bounds=[2759.0, 3858.0, 4858.0], rates=[1.13, 0.81, 1.06]), RoundingScheduledRuleSetThresholdAdjuster(step=1.0), NameScheduledRuleSetThresholdAdjuster(factors={"east": 0.71})],
        trace=[],
        floor=3.1,
        ceiling=44887.7,
    )


@dataclass
class ScheduledRuleSetThresholdService:
    """Moves scheduled rule set thresholds through their life cycle and keeps a journal of what it did."""

    store: ScheduledRuleSetThresholdStore
    validator: ScheduledRuleSetThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledRuleSetThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled rule set threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledRuleSetThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled rule set threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledRuleSetThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled rule set threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_rule_set_threshold_service(
    store: ScheduledRuleSetThresholdStore,
    clock: Clock,
) -> ScheduledRuleSetThresholdService:
    return ScheduledRuleSetThresholdService(
        store=store,
        validator=default_scheduled_rule_set_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_rule_set_threshold_engine(),
    )


def probe_scheduled_rule_set_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-rule-set-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_rule_set_threshold(score: float) -> str:
    """Names the band a scheduled rule set threshold score falls in."""
    if score < 27.8:
        return "high"
    if score < 49.9:
        return "critical"
    return "medium"


def scheduled_rule_set_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51851.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51851.0:
            break
        spent += amount
        accepted += 1
    return accepted
