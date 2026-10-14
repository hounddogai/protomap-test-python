"""Dimension rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DimensionRuleStatus(StrEnum):
    """Where a dimension rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DimensionRule:
    """A dimension rule as the dimension team keeps it."""

    code: str
    title: str
    capacity: int
    schema_version: int
    grace_days: int
    source: str
    status: DimensionRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DimensionRuleStatus) -> bool:
        match self.status:
            case DimensionRuleStatus.DRAFT:
                match next_:
                    case DimensionRuleStatus.PENDING | DimensionRuleStatus.SUSPENDED:
                        return True
                return False
            case DimensionRuleStatus.PENDING:
                match next_:
                    case DimensionRuleStatus.ACTIVE | DimensionRuleStatus.SUSPENDED:
                        return True
                return False
            case DimensionRuleStatus.ACTIVE:
                match next_:
                    case DimensionRuleStatus.CLOSED:
                        return True
                return False
            case DimensionRuleStatus.SUSPENDED:
                return next_ == DimensionRuleStatus.CLOSED
        return False

    def move_to(self, next_: DimensionRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.schema_version) + float(self.grace_days), 2)

    def copy(self) -> DimensionRule:
        return DimensionRule(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            schema_version=self.schema_version,
            grace_days=self.grace_days,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_rule(code: str, title: str) -> DimensionRule:
    """Starts a dimension rule in status draft."""
    return DimensionRule(
        code=code,
        title=title,
        capacity=0,
        schema_version=0,
        grace_days=0,
        source="",
        status=DimensionRuleStatus.DRAFT,
    )


class DimensionRuleRule(Protocol):
    """A rule a dimension rule must pass. Check returns its problems, or none."""

    def check(self, item: DimensionRule) -> list[str]: ...


@dataclass
class DimensionRuleRequiredSourceRule:
    message: str

    def check(self, item: DimensionRule) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionRuleRequiredTitleRule:
    message: str

    def check(self, item: DimensionRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionRuleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DimensionRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class DimensionRuleTitleLengthRule:
    max_length: int

    def check(self, item: DimensionRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionRuleRequiredCodeRule:
    message: str

    def check(self, item: DimensionRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionRuleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DimensionRule) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionRuleValidator:
    """Runs every rule of a dimension rule."""

    rules: list[DimensionRuleRule]

    def validate(self, item: DimensionRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_rule_validator() -> DimensionRuleValidator:
    return DimensionRuleValidator(
        rules=[DimensionRuleRequiredSourceRule(message="dimension rule needs an entry"), DimensionRuleRequiredTitleRule(message="dimension rule needs a value"), DimensionRuleAllowedTitleRule(allowed=["fallback", "manual"]), DimensionRuleTitleLengthRule(max_length=1000), DimensionRuleRequiredCodeRule(message="dimension rule needs this field"), DimensionRuleGraceDaysRangeRule(min=3600, max=86400)],
    )


class DimensionRuleStore(Protocol):
    """Keeps dimension rules by code."""

    def find(self, code: str) -> DimensionRule | None: ...

    def save(self, item: DimensionRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionRule]: ...


@dataclass
class MemoryDimensionRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionRule]
    order: list[str]

    def find(self, code: str) -> DimensionRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionRule) -> None:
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

    def list(self) -> list[DimensionRule]:
        out: list[DimensionRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_rule_store() -> DimensionRuleStore:
    return MemoryDimensionRuleStore(items={}, order=[])


@dataclass
class CachedDimensionRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionRuleStore
    entries: dict[str, DimensionRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionRule]:
        return self.inner.list()


def new_cached_dimension_rule_store(inner: MemoryDimensionRuleStore, ttl: int, clock: Clock) -> DimensionRuleStore:
    return CachedDimensionRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionRuleQuery:
    """Selects dimension rules. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionRule]) -> list[DimensionRule]:
        matched: list[DimensionRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_rules(store: DimensionRuleStore, query: DimensionRuleQuery) -> list[DimensionRule]:
    return query.apply(store.list())


class DimensionRuleFactor(Protocol):
    """One step of the dimension rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionRule, value: float) -> float: ...


@dataclass
class CapDimensionRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDimensionRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionRuleCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: DimensionRule, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class SourceDimensionRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DimensionRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionRuleEngine:
    """Runs the dimension rule steps in order and keeps a trace of each."""

    steps: list[DimensionRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionRule) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DimensionRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_rule_engine() -> DimensionRuleEngine:
    return DimensionRuleEngine(
        steps=[CapDimensionRuleAdjuster(cap=8804.0), RoundingDimensionRuleAdjuster(step=0.1), DimensionRuleCapacityOffsetAdjuster(weight=1.61), SourceDimensionRuleAdjuster(factors={"central": 0.72, "online": 1.33})],
        trace=[],
        floor=1.7,
        ceiling=5156.8,
    )


@dataclass
class DimensionRuleService:
    """Moves dimension rules through their life cycle and keeps a journal of what it did."""

    store: DimensionRuleStore
    validator: DimensionRuleValidator
    clock: Clock
    journal: list[str]
    engine: DimensionRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension rule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_dimension_rule_service(store: DimensionRuleStore, clock: Clock) -> DimensionRuleService:
    return DimensionRuleService(
        store=store,
        validator=default_dimension_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_rule_engine(),
    )


def probe_dimension_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_dimension_rule_code(code: str) -> str:
    """Puts a dimension rule code in its canonical DR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DR-"):
        return clean
    return f"DR-{clean.replace(' ', '-')}"
