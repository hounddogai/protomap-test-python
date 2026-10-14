"""Expectation tiers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationTierStatus(StrEnum):
    """Where a expectation tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExpectationTier:
    """A expectation tier. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    feature_name: str
    capacity: int
    ratio: float
    ceiling: float
    status: ExpectationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationTierStatus) -> bool:
        match self.status:
            case ExpectationTierStatus.REQUESTED:
                return next_ == ExpectationTierStatus.GRANTED or next_ == ExpectationTierStatus.EXPIRED
            case ExpectationTierStatus.GRANTED:
                return next_ == ExpectationTierStatus.EXPIRED
            case ExpectationTierStatus.REVOKED:
                return next_ == ExpectationTierStatus.EXPIRED
        return False

    def move_to(self, next_: ExpectationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation tier'} {self.code}"

    def effective_value(self) -> float:
        return round(self.ratio + float(self.capacity), 2)

    def copy(self) -> ExpectationTier:
        return ExpectationTier(
            code=self.code,
            name=self.name,
            currency=self.currency,
            feature_name=self.feature_name,
            capacity=self.capacity,
            ratio=self.ratio,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_expectation_tier(code: str, name: str) -> ExpectationTier:
    """Starts a expectation tier in status requested."""
    return ExpectationTier(
        code=code,
        name=name,
        currency="",
        feature_name="",
        capacity=0,
        ratio=0.0,
        ceiling=0.0,
        status=ExpectationTierStatus.REQUESTED,
    )


class ExpectationTierRule(Protocol):
    """A rule a expectation tier must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationTier) -> list[str]: ...


@dataclass
class ExpectationTierCurrencyLengthRule:
    max_length: int

    def check(self, item: ExpectationTier) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationTierRequiredCurrencyRule:
    message: str

    def check(self, item: ExpectationTier) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationTierRequiredFeatureNameRule:
    message: str

    def check(self, item: ExpectationTier) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationTierValidator:
    """Runs every rule of a expectation tier."""

    rules: list[ExpectationTierRule]

    def validate(self, item: ExpectationTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_tier_validator() -> ExpectationTierValidator:
    return ExpectationTierValidator(
        rules=[ExpectationTierCurrencyLengthRule(max_length=64), ExpectationTierRequiredCurrencyRule(message="expectation tier needs an entry"), ExpectationTierRequiredFeatureNameRule(message="expectation tier needs a value")],
    )


class ExpectationTierStore(Protocol):
    """Keeps expectation tiers by code."""

    def find(self, code: str) -> ExpectationTier | None: ...

    def save(self, item: ExpectationTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationTier]: ...


@dataclass
class MemoryExpectationTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationTier]
    order: list[str]

    def find(self, code: str) -> ExpectationTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationTier) -> None:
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

    def list(self) -> list[ExpectationTier]:
        out: list[ExpectationTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_tier_store() -> ExpectationTierStore:
    return MemoryExpectationTierStore(items={}, order=[])


@dataclass
class CachedExpectationTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationTierStore
    entries: dict[str, ExpectationTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationTier]:
        return self.inner.list()


def new_cached_expectation_tier_store(
    inner: MemoryExpectationTierStore,
    ttl: int,
    clock: Clock,
) -> ExpectationTierStore:
    return CachedExpectationTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationTierQuery:
    """Selects expectation tiers. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationTier]) -> list[ExpectationTier]:
        matched: list[ExpectationTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_tiers(store: ExpectationTierStore, query: ExpectationTierQuery) -> list[ExpectationTier]:
    return query.apply(store.list())


class ExpectationTierAdjuster(Protocol):
    """One step of the expectation tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationTier, value: float) -> float: ...


@dataclass
class RoundingExpectationTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationTierRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ExpectationTier, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class FlaggedExpectationTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExpectationTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExpectationTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExpectationTierEngine:
    """Runs the expectation tier steps in order and keeps a trace of each."""

    steps: list[ExpectationTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationTier) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ExpectationTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_tier_engine(flags: Registry) -> ExpectationTierEngine:
    return ExpectationTierEngine(
        steps=[RoundingExpectationTierAdjuster(step=0.1), ExpectationTierRatioOffsetAdjuster(weight=1.2), FlaggedExpectationTierAdjuster(flags=flags, flag="expectation-tier-manual", percent=-0.8), TieredExpectationTierAdjuster(bounds=[1813.0, 4274.0], rates=[0.91, 0.89]), MinimumExpectationTierAdjuster(minimum=15.9)],
        trace=[],
        floor=3.8,
        ceiling=77401.4,
    )


@dataclass
class ExpectationTierReport:
    """Totals of expectation tiers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_expectation_tier_report(title: str, items: list[ExpectationTier], clock: Clock) -> ExpectationTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationTierWorkflow:
    """Moves expectation tiers through their life cycle and keeps a journal of what it did."""

    store: ExpectationTierStore
    validator: ExpectationTierValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationTierStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationTierStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation tier {code} not found")
        result = self.engine.evaluate(item)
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


def new_expectation_tier_workflow(
    store: ExpectationTierStore,
    clock: Clock,
    flags: Registry,
) -> ExpectationTierWorkflow:
    return ExpectationTierWorkflow(
        store=store,
        validator=default_expectation_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_tier_engine(flags),
    )


def normalize_expectation_tier_code(code: str) -> str:
    """Puts a expectation tier code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def expectation_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35870.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35870.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_expectation_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
