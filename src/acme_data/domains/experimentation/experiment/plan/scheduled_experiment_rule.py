"""Scheduled experiment rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledExperimentRuleStatus(StrEnum):
    """Where a scheduled experiment rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledExperimentRule:
    """A scheduled experiment rule. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    label: str
    segment: str
    created_at: int
    quantity: int
    batch_size: int
    freshness_hours: int
    status: ScheduledExperimentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExperimentRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledExperimentRuleStatus) -> bool:
        match self.status:
            case ScheduledExperimentRuleStatus.PROPOSED:
                return next_ == ScheduledExperimentRuleStatus.WITHDRAWN
            case ScheduledExperimentRuleStatus.APPROVED:
                match next_:
                    case ScheduledExperimentRuleStatus.REJECTED:
                        return True
                return False
            case ScheduledExperimentRuleStatus.REJECTED:
                match next_:
                    case ScheduledExperimentRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledExperimentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled experiment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled experiment rule'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.created_at) - float(self.batch_size), 2)

    def copy(self) -> ScheduledExperimentRule:
        return ScheduledExperimentRule(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            label=self.label,
            segment=self.segment,
            created_at=self.created_at,
            quantity=self.quantity,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_experiment_rule(code: str, title: str) -> ScheduledExperimentRule:
    """Starts a scheduled experiment rule in status proposed."""
    return ScheduledExperimentRule(
        code=code,
        title=title,
        window_days=0,
        label="",
        segment="",
        created_at=0,
        quantity=0,
        batch_size=0,
        freshness_hours=0,
        status=ScheduledExperimentRuleStatus.PROPOSED,
    )


class ScheduledExperimentRuleRule(Protocol):
    """A rule a scheduled experiment rule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExperimentRule) -> list[str]: ...


@dataclass
class ScheduledExperimentRuleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExperimentRule) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExperimentRuleRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledExperimentRule) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentRuleRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExperimentRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentRuleValidator:
    """Runs every rule of a scheduled experiment rule."""

    rules: list[ScheduledExperimentRuleRule]

    def validate(self, item: ScheduledExperimentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExperimentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExperimentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_experiment_rule_validator() -> ScheduledExperimentRuleValidator:
    return ScheduledExperimentRuleValidator(
        rules=[ScheduledExperimentRuleQuantityRangeRule(min=32, max=86400), ScheduledExperimentRuleRequiredSegmentRule(message="scheduled experiment rule needs a value"), ScheduledExperimentRuleRequiredCodeRule(message="scheduled experiment rule needs this field")],
    )


class ScheduledExperimentRuleStore(Protocol):
    """Keeps scheduled experiment rules by code."""

    def find(self, code: str) -> ScheduledExperimentRule | None: ...

    def save(self, item: ScheduledExperimentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExperimentRule]: ...


@dataclass
class MemoryScheduledExperimentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExperimentRule]
    order: list[str]

    def find(self, code: str) -> ScheduledExperimentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExperimentRule) -> None:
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

    def list(self) -> list[ScheduledExperimentRule]:
        out: list[ScheduledExperimentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_experiment_rule_store() -> ScheduledExperimentRuleStore:
    return MemoryScheduledExperimentRuleStore(items={}, order=[])


@dataclass
class CachedScheduledExperimentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExperimentRuleStore
    entries: dict[str, ScheduledExperimentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExperimentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExperimentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExperimentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExperimentRule]:
        return self.inner.list()


def new_cached_scheduled_experiment_rule_store(
    inner: MemoryScheduledExperimentRuleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExperimentRuleStore:
    return CachedScheduledExperimentRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExperimentRuleQuery:
    """Selects scheduled experiment rules. Empty fields match all."""

    segment: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExperimentRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExperimentRule]) -> list[ScheduledExperimentRule]:
        matched: list[ScheduledExperimentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_experiment_rules(
    store: ScheduledExperimentRuleStore,
    query: ScheduledExperimentRuleQuery,
) -> list[ScheduledExperimentRule]:
    return query.apply(store.list())


class ScheduledExperimentRuleAdjuster(Protocol):
    """One step of the scheduled experiment rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExperimentRule, value: float) -> float: ...


@dataclass
class MinimumScheduledExperimentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExperimentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledExperimentRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledExperimentRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledExperimentRuleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ScheduledExperimentRule, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CapScheduledExperimentRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExperimentRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledExperimentRuleEngine:
    """Runs the scheduled experiment rule steps in order and keeps a trace of each."""

    steps: list[ScheduledExperimentRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledExperimentRule) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExperimentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_experiment_rule_engine(flags: Registry) -> ScheduledExperimentRuleEngine:
    return ScheduledExperimentRuleEngine(
        steps=[MinimumScheduledExperimentRuleAdjuster(minimum=21.1), FlaggedScheduledExperimentRuleAdjuster(flags=flags, flag="scheduled-experiment-rule-weighted", percent=0.5), ScheduledExperimentRuleWindowDaysOffsetAdjuster(weight=1.96), CapScheduledExperimentRuleAdjuster(cap=2203.0)],
        trace=[],
        floor=2.8,
        ceiling=69621.5,
    )


@dataclass
class ScheduledExperimentRuleDesk:
    """Moves scheduled experiment rules through their life cycle and keeps a journal of what it did."""

    store: ScheduledExperimentRuleStore
    validator: ScheduledExperimentRuleValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledExperimentRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExperimentRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExperimentRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment rule {code} not found")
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


def new_scheduled_experiment_rule_desk(
    store: ScheduledExperimentRuleStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledExperimentRuleDesk:
    return ScheduledExperimentRuleDesk(
        store=store,
        validator=default_scheduled_experiment_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_experiment_rule_engine(flags),
    )


def scheduled_experiment_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92479.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92479.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_experiment_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
