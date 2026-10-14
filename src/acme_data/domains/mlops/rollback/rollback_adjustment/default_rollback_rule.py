"""Default rollback rules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultRollbackRuleStatus(StrEnum):
    """Where a default rollback rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultRollbackRule:
    """The record of a default rollback rule and its current status."""

    code: str
    name: str
    region: str
    sequence: int
    approved: bool
    column: str
    weight: float
    status: DefaultRollbackRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRollbackRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultRollbackRuleStatus) -> bool:
        match self.status:
            case DefaultRollbackRuleStatus.DRAFT:
                return next_ == DefaultRollbackRuleStatus.PENDING or next_ == DefaultRollbackRuleStatus.ACTIVE
            case DefaultRollbackRuleStatus.PENDING:
                match next_:
                    case DefaultRollbackRuleStatus.SUSPENDED:
                        return True
                return False
            case DefaultRollbackRuleStatus.ACTIVE:
                return next_ == DefaultRollbackRuleStatus.CLOSED
            case DefaultRollbackRuleStatus.SUSPENDED:
                return next_ == DefaultRollbackRuleStatus.CLOSED
        return False

    def move_to(self, next_: DefaultRollbackRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rollback rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.sequence) - self.weight, 2)

    def copy(self) -> DefaultRollbackRule:
        return DefaultRollbackRule(
            code=self.code,
            name=self.name,
            region=self.region,
            sequence=self.sequence,
            approved=self.approved,
            column=self.column,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_rollback_rule(code: str, name: str) -> DefaultRollbackRule:
    """Starts a default rollback rule in status draft."""
    return DefaultRollbackRule(
        code=code,
        name=name,
        region="",
        sequence=0,
        approved=False,
        column="",
        weight=0.0,
        status=DefaultRollbackRuleStatus.DRAFT,
    )


class DefaultRollbackRuleRule(Protocol):
    """A rule a default rollback rule must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRollbackRule) -> list[str]: ...


@dataclass
class DefaultRollbackRuleRequiredColumnRule:
    message: str

    def check(self, item: DefaultRollbackRule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackRuleRegionLengthRule:
    max_length: int

    def check(self, item: DefaultRollbackRule) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRollbackRuleNameLengthRule:
    max_length: int

    def check(self, item: DefaultRollbackRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRollbackRuleAllowedRegionRule:
    allowed: list[str]

    def check(self, item: DefaultRollbackRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is missing"]
        return []


@dataclass
class DefaultRollbackRuleRequiredRegionRule:
    message: str

    def check(self, item: DefaultRollbackRule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRollbackRuleCodePrefixRule:
    prefix: str

    def check(self, item: DefaultRollbackRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultRollbackRuleValidator:
    """Runs every rule of a default rollback rule."""

    rules: list[DefaultRollbackRuleRule]

    def validate(self, item: DefaultRollbackRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultRollbackRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRollbackRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rollback_rule_validator() -> DefaultRollbackRuleValidator:
    return DefaultRollbackRuleValidator(
        rules=[DefaultRollbackRuleRequiredColumnRule(message="default rollback rule needs a value"), DefaultRollbackRuleRegionLengthRule(max_length=16), DefaultRollbackRuleNameLengthRule(max_length=255), DefaultRollbackRuleAllowedRegionRule(allowed=[]), DefaultRollbackRuleRequiredRegionRule(message="default rollback rule needs an entry"), DefaultRollbackRuleCodePrefixRule(prefix="OPS")],
    )


class DefaultRollbackRuleStore(Protocol):
    """Keeps default rollback rules by code."""

    def find(self, code: str) -> DefaultRollbackRule | None: ...

    def save(self, item: DefaultRollbackRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRollbackRule]: ...


@dataclass
class MemoryDefaultRollbackRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRollbackRule]
    order: list[str]

    def find(self, code: str) -> DefaultRollbackRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRollbackRule) -> None:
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

    def list(self) -> list[DefaultRollbackRule]:
        out: list[DefaultRollbackRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rollback_rule_store() -> DefaultRollbackRuleStore:
    return MemoryDefaultRollbackRuleStore(items={}, order=[])


@dataclass
class CachedDefaultRollbackRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRollbackRuleStore
    entries: dict[str, DefaultRollbackRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRollbackRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRollbackRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRollbackRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRollbackRule]:
        return self.inner.list()


def new_cached_default_rollback_rule_store(
    inner: MemoryDefaultRollbackRuleStore,
    ttl: int,
    clock: Clock,
) -> DefaultRollbackRuleStore:
    return CachedDefaultRollbackRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRollbackRuleQuery:
    """Selects default rollback rules. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRollbackRule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRollbackRule]) -> list[DefaultRollbackRule]:
        matched: list[DefaultRollbackRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rollback_rules(
    store: DefaultRollbackRuleStore,
    query: DefaultRollbackRuleQuery,
) -> list[DefaultRollbackRule]:
    return query.apply(store.list())


class DefaultRollbackRuleFactor(Protocol):
    """One step of the default rollback rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultRollbackRule, value: float) -> float: ...


@dataclass
class TieredDefaultRollbackRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultRollbackRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultRollbackRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultRollbackRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultRollbackRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultRollbackRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultRollbackRuleEngine:
    """Runs the default rollback rule steps in order and keeps a trace of each."""

    steps: list[DefaultRollbackRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultRollbackRule) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[DefaultRollbackRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_rollback_rule_engine() -> DefaultRollbackRuleEngine:
    return DefaultRollbackRuleEngine(
        steps=[TieredDefaultRollbackRuleAdjuster(bounds=[3280.0, 8728.0], rates=[1.03, 0.96]), MinimumDefaultRollbackRuleAdjuster(minimum=25.4), CapDefaultRollbackRuleAdjuster(cap=48925.0)],
        trace=[],
        floor=4.8,
        ceiling=30496.8,
    )


def probe_default_rollback_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-rollback-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def default_rollback_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75967.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75967.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_rollback_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
