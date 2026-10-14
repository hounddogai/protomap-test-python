"""Default chargeback rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultChargebackRuleStatus(StrEnum):
    """Where a default chargeback rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultChargebackRule:
    """A default chargeback rule as the chargeback team keeps it."""

    code: str
    title: str
    phone: str
    capacity: int
    retries: int
    external_ref: str
    drift: float
    pinned: bool
    status: DefaultChargebackRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultChargebackRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultChargebackRuleStatus) -> bool:
        match self.status:
            case DefaultChargebackRuleStatus.IDLE:
                return next_ == DefaultChargebackRuleStatus.STOPPED
            case DefaultChargebackRuleStatus.WARMING:
                match next_:
                    case DefaultChargebackRuleStatus.DRAINING:
                        return True
                return False
            case DefaultChargebackRuleStatus.READY:
                match next_:
                    case DefaultChargebackRuleStatus.STOPPED:
                        return True
                return False
            case DefaultChargebackRuleStatus.DRAINING:
                match next_:
                    case DefaultChargebackRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultChargebackRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default chargeback rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(float(self.capacity) * float(self.retries), 2)

    def copy(self) -> DefaultChargebackRule:
        return DefaultChargebackRule(
            code=self.code,
            title=self.title,
            phone=self.phone,
            capacity=self.capacity,
            retries=self.retries,
            external_ref=self.external_ref,
            drift=self.drift,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_chargeback_rule(code: str, title: str) -> DefaultChargebackRule:
    """Starts a default chargeback rule in status idle."""
    return DefaultChargebackRule(
        code=code,
        title=title,
        phone="",
        capacity=0,
        retries=0,
        external_ref="",
        drift=0.0,
        pinned=False,
        status=DefaultChargebackRuleStatus.IDLE,
    )


class DefaultChargebackRuleRule(Protocol):
    """A rule a default chargeback rule must pass. Check returns its problems, or none."""

    def check(self, item: DefaultChargebackRule) -> list[str]: ...


@dataclass
class DefaultChargebackRulePinnedGuardRule:
    limit: int

    def check(self, item: DefaultChargebackRule) -> list[str]:
        if item.pinned and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultChargebackRuleDriftRangeRule:
    min: float
    max: float

    def check(self, item: DefaultChargebackRule) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class DefaultChargebackRuleTitleLengthRule:
    max_length: int

    def check(self, item: DefaultChargebackRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultChargebackRuleRequiredPhoneRule:
    message: str

    def check(self, item: DefaultChargebackRule) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultChargebackRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultChargebackRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class DefaultChargebackRuleValidator:
    """Runs every rule of a default chargeback rule."""

    rules: list[DefaultChargebackRuleRule]

    def validate(self, item: DefaultChargebackRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultChargebackRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultChargebackRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_chargeback_rule_validator() -> DefaultChargebackRuleValidator:
    return DefaultChargebackRuleValidator(
        rules=[DefaultChargebackRulePinnedGuardRule(limit=64), DefaultChargebackRuleDriftRangeRule(min=2.6, max=706.6), DefaultChargebackRuleTitleLengthRule(max_length=3600), DefaultChargebackRuleRequiredPhoneRule(message="default chargeback rule needs this field"), DefaultChargebackRuleAllowedCodeRule(allowed=["capped", "primary", "global"])],
    )


class DefaultChargebackRuleStore(Protocol):
    """Keeps default chargeback rules by code."""

    def find(self, code: str) -> DefaultChargebackRule | None: ...

    def save(self, item: DefaultChargebackRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultChargebackRule]: ...


@dataclass
class MemoryDefaultChargebackRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultChargebackRule]
    order: list[str]

    def find(self, code: str) -> DefaultChargebackRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultChargebackRule) -> None:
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

    def list(self) -> list[DefaultChargebackRule]:
        out: list[DefaultChargebackRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_chargeback_rule_store() -> DefaultChargebackRuleStore:
    return MemoryDefaultChargebackRuleStore(items={}, order=[])


@dataclass
class CachedDefaultChargebackRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultChargebackRuleStore
    entries: dict[str, DefaultChargebackRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultChargebackRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultChargebackRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultChargebackRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultChargebackRule]:
        return self.inner.list()


def new_cached_default_chargeback_rule_store(
    inner: MemoryDefaultChargebackRuleStore,
    ttl: int,
    clock: Clock,
) -> DefaultChargebackRuleStore:
    return CachedDefaultChargebackRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultChargebackRuleQuery:
    """Selects default chargeback rules. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultChargebackRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultChargebackRule]) -> list[DefaultChargebackRule]:
        matched: list[DefaultChargebackRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_chargeback_rules(
    store: DefaultChargebackRuleStore,
    query: DefaultChargebackRuleQuery,
) -> list[DefaultChargebackRule]:
    return query.apply(store.list())


class DefaultChargebackRuleModifier(Protocol):
    """One step of the default chargeback rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultChargebackRule, value: float) -> float: ...


@dataclass
class TieredDefaultChargebackRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultChargebackRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultChargebackRuleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DefaultChargebackRule, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingDefaultChargebackRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultChargebackRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultChargebackRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultChargebackRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultChargebackRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultChargebackRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultChargebackRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultChargebackRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultChargebackRuleEngine:
    """Runs the default chargeback rule steps in order and keeps a trace of each."""

    steps: list[DefaultChargebackRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultChargebackRule) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultChargebackRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_chargeback_rule_engine(flags: Registry) -> DefaultChargebackRuleEngine:
    return DefaultChargebackRuleEngine(
        steps=[TieredDefaultChargebackRuleAdjuster(bounds=[1876.0, 3143.0, 9866.0], rates=[0.8, 1.03, 1.09]), DefaultChargebackRuleRetriesOffsetAdjuster(weight=1.15), RoundingDefaultChargebackRuleAdjuster(step=0.1), CapDefaultChargebackRuleAdjuster(cap=20043.0), FlaggedDefaultChargebackRuleAdjuster(flags=flags, flag="default-chargeback-rule-lenient", percent=-2.1), MinimumDefaultChargebackRuleAdjuster(minimum=8.1)],
        trace=[],
        floor=1.1,
        ceiling=97377.3,
    )


@dataclass
class DefaultChargebackRuleCoordinator:
    """Moves default chargeback rules through their life cycle and keeps a journal of what it did."""

    store: DefaultChargebackRuleStore
    validator: DefaultChargebackRuleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultChargebackRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default chargeback rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultChargebackRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default chargeback rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultChargebackRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default chargeback rule {code} not found")
        result = self.engine.evaluate(item)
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


def new_default_chargeback_rule_coordinator(
    store: DefaultChargebackRuleStore,
    clock: Clock,
    flags: Registry,
) -> DefaultChargebackRuleCoordinator:
    return DefaultChargebackRuleCoordinator(
        store=store,
        validator=default_default_chargeback_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_default_chargeback_rule_engine(flags),
    )


def merge_default_chargeback_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_chargeback_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def default_chargeback_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50103.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50103.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_chargeback_rule_code(code: str) -> str:
    """Puts a default chargeback rule code in its canonical DCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCR-"):
        return clean
    return f"DCR-{clean.replace(' ', '-')}"
