"""Legacy dead letter rules: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyDeadLetterRuleStatus(StrEnum):
    """Where a legacy dead letter rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyDeadLetterRule:
    """The record of a legacy dead letter rule and its current status."""

    code: str
    label: str
    margin: float
    capacity: int
    minimum: float
    accuracy: float
    country: str
    status: LegacyDeadLetterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeadLetterRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeadLetterRuleStatus) -> bool:
        match self.status:
            case LegacyDeadLetterRuleStatus.PLANNED:
                match next_:
                    case LegacyDeadLetterRuleStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyDeadLetterRuleStatus.SCHEDULED:
                match next_:
                    case LegacyDeadLetterRuleStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyDeadLetterRuleStatus.IN_PROGRESS:
                return next_ == LegacyDeadLetterRuleStatus.CANCELLED
            case LegacyDeadLetterRuleStatus.COMPLETED:
                match next_:
                    case LegacyDeadLetterRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDeadLetterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dead letter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy dead letter rule'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.minimum - self.accuracy, 2)

    def copy(self) -> LegacyDeadLetterRule:
        return LegacyDeadLetterRule(
            code=self.code,
            label=self.label,
            margin=self.margin,
            capacity=self.capacity,
            minimum=self.minimum,
            accuracy=self.accuracy,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_dead_letter_rule(code: str, label: str) -> LegacyDeadLetterRule:
    """Starts a legacy dead letter rule in status planned."""
    return LegacyDeadLetterRule(
        code=code,
        label=label,
        margin=0.0,
        capacity=0,
        minimum=0.0,
        accuracy=0.0,
        country="",
        status=LegacyDeadLetterRuleStatus.PLANNED,
    )


class LegacyDeadLetterRuleRule(Protocol):
    """A rule a legacy dead letter rule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeadLetterRule) -> list[str]: ...


@dataclass
class LegacyDeadLetterRuleRequiredCountryRule:
    message: str

    def check(self, item: LegacyDeadLetterRule) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeadLetterRuleRequiredLabelRule:
    message: str

    def check(self, item: LegacyDeadLetterRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeadLetterRuleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyDeadLetterRule) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class LegacyDeadLetterRuleValidator:
    """Runs every rule of a legacy dead letter rule."""

    rules: list[LegacyDeadLetterRuleRule]

    def validate(self, item: LegacyDeadLetterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeadLetterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeadLetterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dead_letter_rule_validator() -> LegacyDeadLetterRuleValidator:
    return LegacyDeadLetterRuleValidator(
        rules=[LegacyDeadLetterRuleRequiredCountryRule(message="legacy dead letter rule needs a value"), LegacyDeadLetterRuleRequiredLabelRule(message="legacy dead letter rule needs a value"), LegacyDeadLetterRuleMinimumRangeRule(min=2.3, max=689.2)],
    )


class LegacyDeadLetterRuleStore(Protocol):
    """Keeps legacy dead letter rules by code."""

    def find(self, code: str) -> LegacyDeadLetterRule | None: ...

    def save(self, item: LegacyDeadLetterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeadLetterRule]: ...


@dataclass
class MemoryLegacyDeadLetterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeadLetterRule]
    order: list[str]

    def find(self, code: str) -> LegacyDeadLetterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeadLetterRule) -> None:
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

    def list(self) -> list[LegacyDeadLetterRule]:
        out: list[LegacyDeadLetterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dead_letter_rule_store() -> LegacyDeadLetterRuleStore:
    return MemoryLegacyDeadLetterRuleStore(items={}, order=[])


@dataclass
class CachedLegacyDeadLetterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeadLetterRuleStore
    entries: dict[str, LegacyDeadLetterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeadLetterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeadLetterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeadLetterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeadLetterRule]:
        return self.inner.list()


def new_cached_legacy_dead_letter_rule_store(
    inner: MemoryLegacyDeadLetterRuleStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeadLetterRuleStore:
    return CachedLegacyDeadLetterRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeadLetterRuleQuery:
    """Selects legacy dead letter rules. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeadLetterRule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeadLetterRule]) -> list[LegacyDeadLetterRule]:
        matched: list[LegacyDeadLetterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dead_letter_rules(
    store: LegacyDeadLetterRuleStore,
    query: LegacyDeadLetterRuleQuery,
) -> list[LegacyDeadLetterRule]:
    return query.apply(store.list())


class LegacyDeadLetterRuleStep(Protocol):
    """One step of the legacy dead letter rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDeadLetterRule, value: float) -> float: ...


@dataclass
class TieredLegacyDeadLetterRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDeadLetterRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryLegacyDeadLetterRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LegacyDeadLetterRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyDeadLetterRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDeadLetterRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyDeadLetterRuleMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: LegacyDeadLetterRule, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class FlaggedLegacyDeadLetterRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDeadLetterRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyDeadLetterRuleEngine:
    """Runs the legacy dead letter rule steps in order and keeps a trace of each."""

    steps: list[LegacyDeadLetterRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyDeadLetterRule) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyDeadLetterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_dead_letter_rule_engine(flags: Registry) -> LegacyDeadLetterRuleEngine:
    return LegacyDeadLetterRuleEngine(
        steps=[TieredLegacyDeadLetterRuleAdjuster(bounds=[268.0, 2637.0, 7227.0, 8415.0], rates=[0.83, 1.09, 0.92, 0.88]), CountryLegacyDeadLetterRuleAdjuster(factors={"east": 0.72}), MinimumLegacyDeadLetterRuleAdjuster(minimum=15.1), LegacyDeadLetterRuleMinimumOffsetAdjuster(weight=0.67), FlaggedLegacyDeadLetterRuleAdjuster(flags=flags, flag="legacy-dead-letter-rule-strict", percent=1.5)],
        trace=[],
        floor=2.0,
        ceiling=8669.2,
    )


@dataclass
class LegacyDeadLetterRuleView:
    """How screens and exports show a legacy dead letter rule."""

    code: str
    label_text: str
    margin: str
    capacity: str
    minimum_text: str
    accuracy: str
    country: str
    status_label: str


def to_legacy_dead_letter_rule_view(item: LegacyDeadLetterRule) -> LegacyDeadLetterRuleView:
    return LegacyDeadLetterRuleView(
        code=truncate(item.code, 40),
        label_text=item.label,
        margin=format(item.margin, ".2f"),
        capacity=str(item.capacity),
        minimum_text=format(item.minimum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        country=truncate(item.country, 80),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dead_letter_rule_views(items: list[LegacyDeadLetterRule]) -> list[LegacyDeadLetterRuleView]:
    views: list[LegacyDeadLetterRuleView] = []
    for item in items:
        views.append(to_legacy_dead_letter_rule_view(item))
    return views


def sum_legacy_dead_letter_rule_view(view: LegacyDeadLetterRuleView) -> float:
    parsed_margin = float(view.margin)
    parsed_capacity = int(view.capacity)
    parsed_minimum = float(view.minimum_text)
    return parsed_margin + float(parsed_capacity) + parsed_minimum


@dataclass
class LegacyDeadLetterRuleManager:
    """Moves legacy dead letter rules through their life cycle and keeps a journal of what it did."""

    store: LegacyDeadLetterRuleStore
    validator: LegacyDeadLetterRuleValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDeadLetterRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDeadLetterRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDeadLetterRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter rule {code} not found")
        result = self.engine.compute(item)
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


def new_legacy_dead_letter_rule_manager(
    store: LegacyDeadLetterRuleStore,
    clock: Clock,
    flags: Registry,
) -> LegacyDeadLetterRuleManager:
    return LegacyDeadLetterRuleManager(
        store=store,
        validator=default_legacy_dead_letter_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dead_letter_rule_engine(flags),
    )


def classify_legacy_dead_letter_rule(score: float) -> str:
    """Names the band a legacy dead letter rule score falls in."""
    if score < 35.1:
        return "ok"
    if score < 54.2:
        return "high"
    if score < 69.4:
        return "critical"
    if score < 77.5:
        return "watch"
    return "minimal"


def probe_legacy_dead_letter_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-dead-letter-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_dead_letter_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
