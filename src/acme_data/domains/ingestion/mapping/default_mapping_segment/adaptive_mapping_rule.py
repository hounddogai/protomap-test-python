"""Adaptive mapping rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveMappingRuleStatus(StrEnum):
    """Where a adaptive mapping rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveMappingRule:
    """The record of a adaptive mapping rule and its current status."""

    code: str
    label: str
    unit: str
    priority: int
    locale: str
    attempts: int
    freshness_hours: int
    limit: int
    status: AdaptiveMappingRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMappingRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMappingRuleStatus) -> bool:
        match self.status:
            case AdaptiveMappingRuleStatus.OPEN:
                return next_ == AdaptiveMappingRuleStatus.ARCHIVED
            case AdaptiveMappingRuleStatus.IN_REVIEW:
                return next_ == AdaptiveMappingRuleStatus.REOPENED or next_ == AdaptiveMappingRuleStatus.ARCHIVED
            case AdaptiveMappingRuleStatus.RESOLVED:
                return next_ == AdaptiveMappingRuleStatus.ARCHIVED
            case AdaptiveMappingRuleStatus.REOPENED:
                return next_ == AdaptiveMappingRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveMappingRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive mapping rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive mapping rule'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.priority) * float(self.limit), 2)

    def copy(self) -> AdaptiveMappingRule:
        return AdaptiveMappingRule(
            code=self.code,
            label=self.label,
            unit=self.unit,
            priority=self.priority,
            locale=self.locale,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_mapping_rule(code: str, label: str) -> AdaptiveMappingRule:
    """Starts a adaptive mapping rule in status open."""
    return AdaptiveMappingRule(
        code=code,
        label=label,
        unit="",
        priority=0,
        locale="",
        attempts=0,
        freshness_hours=0,
        limit=0,
        status=AdaptiveMappingRuleStatus.OPEN,
    )


class AdaptiveMappingRuleRule(Protocol):
    """A rule a adaptive mapping rule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveMappingRule) -> list[str]: ...


@dataclass
class AdaptiveMappingRuleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveMappingRule) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveMappingRuleUnitLengthRule:
    max_length: int

    def check(self, item: AdaptiveMappingRule) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveMappingRuleRequiredUnitRule:
    message: str

    def check(self, item: AdaptiveMappingRule) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveMappingRuleValidator:
    """Runs every rule of a adaptive mapping rule."""

    rules: list[AdaptiveMappingRuleRule]

    def validate(self, item: AdaptiveMappingRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveMappingRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveMappingRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_mapping_rule_validator() -> AdaptiveMappingRuleValidator:
    return AdaptiveMappingRuleValidator(
        rules=[AdaptiveMappingRuleAttemptsRangeRule(min=1000, max=86400), AdaptiveMappingRuleUnitLengthRule(max_length=255), AdaptiveMappingRuleRequiredUnitRule(message="adaptive mapping rule needs this field")],
    )


class AdaptiveMappingRuleStore(Protocol):
    """Keeps adaptive mapping rules by code."""

    def find(self, code: str) -> AdaptiveMappingRule | None: ...

    def save(self, item: AdaptiveMappingRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMappingRule]: ...


@dataclass
class MemoryAdaptiveMappingRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMappingRule]
    order: list[str]

    def find(self, code: str) -> AdaptiveMappingRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMappingRule) -> None:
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

    def list(self) -> list[AdaptiveMappingRule]:
        out: list[AdaptiveMappingRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_mapping_rule_store() -> AdaptiveMappingRuleStore:
    return MemoryAdaptiveMappingRuleStore(items={}, order=[])


@dataclass
class CachedAdaptiveMappingRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMappingRuleStore
    entries: dict[str, AdaptiveMappingRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMappingRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMappingRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMappingRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMappingRule]:
        return self.inner.list()


def new_cached_adaptive_mapping_rule_store(
    inner: MemoryAdaptiveMappingRuleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMappingRuleStore:
    return CachedAdaptiveMappingRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMappingRuleQuery:
    """Selects adaptive mapping rules. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMappingRule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMappingRule]) -> list[AdaptiveMappingRule]:
        matched: list[AdaptiveMappingRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_mapping_rules(
    store: AdaptiveMappingRuleStore,
    query: AdaptiveMappingRuleQuery,
) -> list[AdaptiveMappingRule]:
    return query.apply(store.list())


class AdaptiveMappingRuleModifier(Protocol):
    """One step of the adaptive mapping rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMappingRule, value: float) -> float: ...


@dataclass
class UnitAdaptiveMappingRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AdaptiveMappingRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveMappingRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveMappingRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveMappingRuleLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: AdaptiveMappingRule, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentAdaptiveMappingRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMappingRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveMappingRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveMappingRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveMappingRuleEngine:
    """Runs the adaptive mapping rule steps in order and keeps a trace of each."""

    steps: list[AdaptiveMappingRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveMappingRule) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveMappingRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_mapping_rule_engine(flags: Registry) -> AdaptiveMappingRuleEngine:
    return AdaptiveMappingRuleEngine(
        steps=[UnitAdaptiveMappingRuleAdjuster(factors={"west": 0.76, "north": 1.05}), FlaggedAdaptiveMappingRuleAdjuster(flags=flags, flag="adaptive-mapping-rule-default", percent=-8.9), AdaptiveMappingRuleLimitOffsetAdjuster(weight=1.81), PercentAdaptiveMappingRuleAdjuster(percent=22.3), MinimumAdaptiveMappingRuleAdjuster(minimum=46.0)],
        trace=[],
        floor=2.1,
        ceiling=76413.2,
    )


@dataclass
class AdaptiveMappingRuleWorkflow:
    """Moves adaptive mapping rules through their life cycle and keeps a journal of what it did."""

    store: AdaptiveMappingRuleStore
    validator: AdaptiveMappingRuleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveMappingRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive mapping rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveMappingRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive mapping rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveMappingRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive mapping rule {code} not found")
        result = self.engine.compute(item)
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


def new_adaptive_mapping_rule_workflow(
    store: AdaptiveMappingRuleStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveMappingRuleWorkflow:
    return AdaptiveMappingRuleWorkflow(
        store=store,
        validator=default_adaptive_mapping_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_mapping_rule_engine(flags),
    )


def adaptive_mapping_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def adaptive_mapping_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_adaptive_mapping_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-mapping-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_mapping_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
