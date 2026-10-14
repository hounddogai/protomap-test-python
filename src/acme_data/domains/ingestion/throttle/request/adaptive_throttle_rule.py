"""Adaptive throttle rules: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.profile.cursor_profile import CursorProfile
from acme_data.domains.ingestion.cursor.profile.manual_cursor_window import manual_cursor_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveThrottleRuleStatus(StrEnum):
    """Where a adaptive throttle rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveThrottleRule:
    """A adaptive throttle rule. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    attempts: int
    rate: float
    status: AdaptiveThrottleRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveThrottleRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveThrottleRuleStatus) -> bool:
        match self.status:
            case AdaptiveThrottleRuleStatus.IDLE:
                return next_ == AdaptiveThrottleRuleStatus.DRAINING
            case AdaptiveThrottleRuleStatus.WARMING:
                match next_:
                    case AdaptiveThrottleRuleStatus.STOPPED:
                        return True
                return False
            case AdaptiveThrottleRuleStatus.READY:
                return next_ == AdaptiveThrottleRuleStatus.DRAINING or next_ == AdaptiveThrottleRuleStatus.STOPPED
            case AdaptiveThrottleRuleStatus.DRAINING:
                match next_:
                    case AdaptiveThrottleRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveThrottleRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive throttle rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(float(self.attempts) - self.rate, 2)

    def copy(self) -> AdaptiveThrottleRule:
        return AdaptiveThrottleRule(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            attempts=self.attempts,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_throttle_rule(code: str, label: str) -> AdaptiveThrottleRule:
    """Starts a adaptive throttle rule in status idle."""
    return AdaptiveThrottleRule(
        code=code,
        label=label,
        feature_name="",
        attempts=0,
        rate=0.0,
        status=AdaptiveThrottleRuleStatus.IDLE,
    )


class AdaptiveThrottleRuleRule(Protocol):
    """A rule a adaptive throttle rule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveThrottleRule) -> list[str]: ...


@dataclass
class AdaptiveThrottleRuleLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveThrottleRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class AdaptiveThrottleRuleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveThrottleRule) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveThrottleRuleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveThrottleRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveThrottleRuleRequiredFeatureNameRule:
    message: str

    def check(self, item: AdaptiveThrottleRule) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveThrottleRuleValidator:
    """Runs every rule of a adaptive throttle rule."""

    rules: list[AdaptiveThrottleRuleRule]

    def validate(self, item: AdaptiveThrottleRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveThrottleRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveThrottleRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_throttle_rule_validator() -> AdaptiveThrottleRuleValidator:
    return AdaptiveThrottleRuleValidator(
        rules=[AdaptiveThrottleRuleLabelLengthRule(max_length=120), AdaptiveThrottleRuleAllowedCodeRule(allowed=["primary", "legacy", "weighted"]), AdaptiveThrottleRuleAttemptsRangeRule(min=16, max=3600), AdaptiveThrottleRuleRequiredCodeRule(message="adaptive throttle rule needs an entry"), AdaptiveThrottleRuleRequiredFeatureNameRule(message="adaptive throttle rule needs a value")],
    )


class AdaptiveThrottleRuleStore(Protocol):
    """Keeps adaptive throttle rules by code."""

    def find(self, code: str) -> AdaptiveThrottleRule | None: ...

    def save(self, item: AdaptiveThrottleRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveThrottleRule]: ...


@dataclass
class MemoryAdaptiveThrottleRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveThrottleRule]
    order: list[str]

    def find(self, code: str) -> AdaptiveThrottleRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveThrottleRule) -> None:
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

    def list(self) -> list[AdaptiveThrottleRule]:
        out: list[AdaptiveThrottleRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_throttle_rule_store() -> AdaptiveThrottleRuleStore:
    return MemoryAdaptiveThrottleRuleStore(items={}, order=[])


@dataclass
class CachedAdaptiveThrottleRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveThrottleRuleStore
    entries: dict[str, AdaptiveThrottleRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveThrottleRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveThrottleRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveThrottleRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveThrottleRule]:
        return self.inner.list()


def new_cached_adaptive_throttle_rule_store(
    inner: MemoryAdaptiveThrottleRuleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveThrottleRuleStore:
    return CachedAdaptiveThrottleRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveThrottleRuleQuery:
    """Selects adaptive throttle rules. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveThrottleRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveThrottleRule]) -> list[AdaptiveThrottleRule]:
        matched: list[AdaptiveThrottleRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_throttle_rules(
    store: AdaptiveThrottleRuleStore,
    query: AdaptiveThrottleRuleQuery,
) -> list[AdaptiveThrottleRule]:
    return query.apply(store.list())


class AdaptiveThrottleRuleStep(Protocol):
    """One step of the adaptive throttle rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveThrottleRule, value: float) -> float: ...


@dataclass
class PercentAdaptiveThrottleRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveThrottleRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveThrottleRuleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: AdaptiveThrottleRule, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapAdaptiveThrottleRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveThrottleRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveThrottleRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveThrottleRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveThrottleRuleEngine:
    """Runs the adaptive throttle rule steps in order and keeps a trace of each."""

    steps: list[AdaptiveThrottleRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveThrottleRule) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveThrottleRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_throttle_rule_engine() -> AdaptiveThrottleRuleEngine:
    return AdaptiveThrottleRuleEngine(
        steps=[PercentAdaptiveThrottleRuleAdjuster(percent=8.5), AdaptiveThrottleRuleRateOffsetAdjuster(weight=0.04), CapAdaptiveThrottleRuleAdjuster(cap=3347.0), RoundingAdaptiveThrottleRuleAdjuster(step=0.25)],
        trace=[],
        floor=1.6,
        ceiling=67688.7,
    )


@dataclass
class AdaptiveThrottleRuleView:
    """How screens and exports show a adaptive throttle rule."""

    code: str
    label: str
    feature_name: str
    attempts: str
    rate: str
    status_label: str


def to_adaptive_throttle_rule_view(item: AdaptiveThrottleRule) -> AdaptiveThrottleRuleView:
    return AdaptiveThrottleRuleView(
        code=item.code,
        label=item.label,
        feature_name=truncate(item.feature_name, 64),
        attempts=str(item.attempts),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_throttle_rule_views(items: list[AdaptiveThrottleRule]) -> list[AdaptiveThrottleRuleView]:
    views: list[AdaptiveThrottleRuleView] = []
    for item in items:
        views.append(to_adaptive_throttle_rule_view(item))
    return views


def sum_adaptive_throttle_rule_view(view: AdaptiveThrottleRuleView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_rate = float(view.rate)
    return float(parsed_attempts) + parsed_rate


def adaptive_throttle_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_throttle_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def adaptive_throttle_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28059.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28059.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_cursor_profiles_for_rule(items: list[CursorProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_throttle_rules_from_profile(items: list[CursorProfile]) -> list[AdaptiveThrottleRule]:
    out: list[AdaptiveThrottleRule] = []
    for item in items:
        derived = new_adaptive_throttle_rule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_adaptive_throttle_rule(item: AdaptiveThrottleRule) -> str:
    return manual_cursor_window_bucket(item.effective_value())
