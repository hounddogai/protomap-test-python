"""Dead letter rules: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterRuleStatus(StrEnum):
    """Where a dead letter rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterRule:
    """A dead letter rule as the dead letter team keeps it."""

    code: str
    label: str
    starts_at: int
    region: str
    freshness_hours: int
    status: DeadLetterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterRuleStatus) -> bool:
        match self.status:
            case DeadLetterRuleStatus.PLANNED:
                match next_:
                    case DeadLetterRuleStatus.IN_PROGRESS | DeadLetterRuleStatus.COMPLETED:
                        return True
                return False
            case DeadLetterRuleStatus.SCHEDULED:
                return next_ == DeadLetterRuleStatus.COMPLETED
            case DeadLetterRuleStatus.IN_PROGRESS:
                match next_:
                    case DeadLetterRuleStatus.CANCELLED:
                        return True
                return False
            case DeadLetterRuleStatus.COMPLETED:
                return next_ == DeadLetterRuleStatus.CANCELLED
        return False

    def move_to(self, next_: DeadLetterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'dead letter rule'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.starts_at), 2)

    def copy(self) -> DeadLetterRule:
        return DeadLetterRule(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            region=self.region,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dead_letter_rule(code: str, label: str) -> DeadLetterRule:
    """Starts a dead letter rule in status planned."""
    return DeadLetterRule(
        code=code,
        label=label,
        starts_at=0,
        region="",
        freshness_hours=0,
        status=DeadLetterRuleStatus.PLANNED,
    )


class DeadLetterRuleRule(Protocol):
    """A rule a dead letter rule must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterRule) -> list[str]: ...


@dataclass
class DeadLetterRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterRule) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterRuleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterRule) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterRuleRequiredLabelRule:
    message: str

    def check(self, item: DeadLetterRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterRuleRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterRuleValidator:
    """Runs every rule of a dead letter rule."""

    rules: list[DeadLetterRuleRule]

    def validate(self, item: DeadLetterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_rule_validator() -> DeadLetterRuleValidator:
    return DeadLetterRuleValidator(
        rules=[DeadLetterRuleStartsAtRangeRule(min=16, max=1000), DeadLetterRuleFreshnessHoursRangeRule(min=255, max=255), DeadLetterRuleRequiredLabelRule(message="dead letter rule needs an entry"), DeadLetterRuleRequiredCodeRule(message="dead letter rule needs a value")],
    )


class DeadLetterRuleStore(Protocol):
    """Keeps dead letter rules by code."""

    def find(self, code: str) -> DeadLetterRule | None: ...

    def save(self, item: DeadLetterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterRule]: ...


@dataclass
class MemoryDeadLetterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterRule]
    order: list[str]

    def find(self, code: str) -> DeadLetterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterRule) -> None:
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

    def list(self) -> list[DeadLetterRule]:
        out: list[DeadLetterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_rule_store() -> DeadLetterRuleStore:
    return MemoryDeadLetterRuleStore(items={}, order=[])


@dataclass
class CachedDeadLetterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterRuleStore
    entries: dict[str, DeadLetterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterRule]:
        return self.inner.list()


def new_cached_dead_letter_rule_store(
    inner: MemoryDeadLetterRuleStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterRuleStore:
    return CachedDeadLetterRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterRuleQuery:
    """Selects dead letter rules. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterRule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterRule]) -> list[DeadLetterRule]:
        matched: list[DeadLetterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_rules(store: DeadLetterRuleStore, query: DeadLetterRuleQuery) -> list[DeadLetterRule]:
    return query.apply(store.list())


class DeadLetterRuleAdjuster(Protocol):
    """One step of the dead letter rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterRule, value: float) -> float: ...


@dataclass
class MinimumDeadLetterRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDeadLetterRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeadLetterRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeadLetterRuleEngine:
    """Runs the dead letter rule steps in order and keeps a trace of each."""

    steps: list[DeadLetterRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterRule) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[DeadLetterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_rule_engine() -> DeadLetterRuleEngine:
    return DeadLetterRuleEngine(
        steps=[MinimumDeadLetterRuleAdjuster(minimum=33.9), TieredDeadLetterRuleAdjuster(bounds=[3249.0, 5541.0], rates=[0.95, 1.0]), CapDeadLetterRuleAdjuster(cap=3335.0)],
        trace=[],
        floor=3.0,
        ceiling=80629.5,
    )


@dataclass
class DeadLetterRuleView:
    """How screens and exports show a dead letter rule."""

    code: str
    label: str
    starts_at: str
    region: str
    freshness_hours: str
    status_label: str


def to_dead_letter_rule_view(item: DeadLetterRule) -> DeadLetterRuleView:
    return DeadLetterRuleView(
        code=truncate(item.code, 64),
        label=item.label,
        starts_at=str(item.starts_at),
        region=item.region,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_rule_views(items: list[DeadLetterRule]) -> list[DeadLetterRuleView]:
    views: list[DeadLetterRuleView] = []
    for item in items:
        views.append(to_dead_letter_rule_view(item))
    return views


def sum_dead_letter_rule_view(view: DeadLetterRuleView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_starts_at) + float(parsed_freshness_hours)


def normalize_dead_letter_rule_code(code: str) -> str:
    """Puts a dead letter rule code in its canonical DLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLR-"):
        return clean
    return f"DLR-{clean.replace(' ', '-')}"


def dead_letter_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_dead_letter_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
