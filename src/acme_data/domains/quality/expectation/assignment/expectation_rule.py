"""Expectation rules: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.rollup.profile_manifest import ProfileManifest, profile_manifest_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ExpectationRuleStatus(StrEnum):
    """Where a expectation rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExpectationRule:
    """The record of a expectation rule and its current status."""

    code: str
    label: str
    margin: float
    pinned: bool
    discount: float
    rate: float
    status: ExpectationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExpectationRuleStatus) -> bool:
        match self.status:
            case ExpectationRuleStatus.PLANNED:
                return next_ == ExpectationRuleStatus.SCHEDULED or next_ == ExpectationRuleStatus.IN_PROGRESS
            case ExpectationRuleStatus.SCHEDULED:
                return next_ == ExpectationRuleStatus.CANCELLED
            case ExpectationRuleStatus.IN_PROGRESS:
                return next_ == ExpectationRuleStatus.COMPLETED or next_ == ExpectationRuleStatus.CANCELLED
            case ExpectationRuleStatus.COMPLETED:
                return next_ == ExpectationRuleStatus.CANCELLED
        return False

    def move_to(self, next_: ExpectationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.discount + self.margin, 2)

    def copy(self) -> ExpectationRule:
        return ExpectationRule(
            code=self.code,
            label=self.label,
            margin=self.margin,
            pinned=self.pinned,
            discount=self.discount,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_expectation_rule(code: str, label: str) -> ExpectationRule:
    """Starts a expectation rule in status planned."""
    return ExpectationRule(
        code=code,
        label=label,
        margin=0.0,
        pinned=False,
        discount=0.0,
        rate=0.0,
        status=ExpectationRuleStatus.PLANNED,
    )


class ExpectationRuleRule(Protocol):
    """A rule a expectation rule must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationRule) -> list[str]: ...


@dataclass
class ExpectationRuleLabelLengthRule:
    max_length: int

    def check(self, item: ExpectationRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationRuleMarginRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationRule) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ExpectationRuleCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationRulePinnedGuardRule:
    limit: float

    def check(self, item: ExpectationRule) -> list[str]:
        if item.pinned and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ExpectationRuleRequiredCodeRule:
    message: str

    def check(self, item: ExpectationRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationRuleValidator:
    """Runs every rule of a expectation rule."""

    rules: list[ExpectationRuleRule]

    def validate(self, item: ExpectationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_rule_validator() -> ExpectationRuleValidator:
    return ExpectationRuleValidator(
        rules=[ExpectationRuleLabelLengthRule(max_length=80), ExpectationRuleMarginRangeRule(min=4.8, max=1278.5), ExpectationRuleCodePrefixRule(prefix="REF"), ExpectationRulePinnedGuardRule(limit=7.8), ExpectationRuleRequiredCodeRule(message="expectation rule needs an entry")],
    )


class ExpectationRuleStore(Protocol):
    """Keeps expectation rules by code."""

    def find(self, code: str) -> ExpectationRule | None: ...

    def save(self, item: ExpectationRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationRule]: ...


@dataclass
class MemoryExpectationRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationRule]
    order: list[str]

    def find(self, code: str) -> ExpectationRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationRule) -> None:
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

    def list(self) -> list[ExpectationRule]:
        out: list[ExpectationRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_rule_store() -> ExpectationRuleStore:
    return MemoryExpectationRuleStore(items={}, order=[])


@dataclass
class CachedExpectationRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationRuleStore
    entries: dict[str, ExpectationRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationRule]:
        return self.inner.list()


def new_cached_expectation_rule_store(
    inner: MemoryExpectationRuleStore,
    ttl: int,
    clock: Clock,
) -> ExpectationRuleStore:
    return CachedExpectationRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationRuleQuery:
    """Selects expectation rules. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationRule]) -> list[ExpectationRule]:
        matched: list[ExpectationRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_rules(store: ExpectationRuleStore, query: ExpectationRuleQuery) -> list[ExpectationRule]:
    return query.apply(store.list())


class ExpectationRuleFactor(Protocol):
    """One step of the expectation rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationRule, value: float) -> float: ...


@dataclass
class TieredExpectationRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExpectationRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingExpectationRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationRuleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ExpectationRule, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapExpectationRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationRuleEngine:
    """Runs the expectation rule steps in order and keeps a trace of each."""

    steps: list[ExpectationRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExpectationRule) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ExpectationRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_expectation_rule_engine() -> ExpectationRuleEngine:
    return ExpectationRuleEngine(
        steps=[TieredExpectationRuleAdjuster(bounds=[1594.0, 4858.0], rates=[0.93, 1.06]), PercentExpectationRuleAdjuster(percent=1.3), MinimumExpectationRuleAdjuster(minimum=47.2), RoundingExpectationRuleAdjuster(step=0.05), ExpectationRuleRateOffsetAdjuster(weight=0.26), CapExpectationRuleAdjuster(cap=35823.0)],
        trace=[],
        floor=4.7,
        ceiling=93250.2,
    )


def merge_expectation_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_expectation_rule(score: float) -> str:
    """Names the band a expectation rule score falls in."""
    if score < 23.7:
        return "minimal"
    if score < 81.1:
        return "high"
    return "ok"


def expectation_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74928.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74928.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_profile_manifests_for_rule(items: list[ProfileManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_expectation_rules_from_manifest(items: list[ProfileManifest]) -> list[ExpectationRule]:
    out: list[ExpectationRule] = []
    for item in items:
        derived = new_expectation_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_expectation_rule(item: ExpectationRule) -> float:
    return profile_manifest_weight(3, True)
