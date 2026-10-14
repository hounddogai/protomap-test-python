"""Tiered parameter rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredParameterRuleStatus(StrEnum):
    """Where a tiered parameter rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredParameterRule:
    """A tiered parameter rule as the parameter team keeps it."""

    code: str
    title: str
    model_id: str
    notes: str
    attempts: int
    status: TieredParameterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterRuleStatus) -> bool:
        match self.status:
            case TieredParameterRuleStatus.OPEN:
                match next_:
                    case TieredParameterRuleStatus.IN_REVIEW | TieredParameterRuleStatus.RESOLVED:
                        return True
                return False
            case TieredParameterRuleStatus.IN_REVIEW:
                match next_:
                    case TieredParameterRuleStatus.ARCHIVED:
                        return True
                return False
            case TieredParameterRuleStatus.RESOLVED:
                match next_:
                    case TieredParameterRuleStatus.REOPENED | TieredParameterRuleStatus.ARCHIVED:
                        return True
                return False
            case TieredParameterRuleStatus.REOPENED:
                return next_ == TieredParameterRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredParameterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> TieredParameterRule:
        return TieredParameterRule(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            notes=self.notes,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_parameter_rule(code: str, title: str) -> TieredParameterRule:
    """Starts a tiered parameter rule in status open."""
    return TieredParameterRule(
        code=code,
        title=title,
        model_id="",
        notes="",
        attempts=0,
        status=TieredParameterRuleStatus.OPEN,
    )


class TieredParameterRuleRule(Protocol):
    """A rule a tiered parameter rule must pass. Check returns its problems, or none."""

    def check(self, item: TieredParameterRule) -> list[str]: ...


@dataclass
class TieredParameterRuleTitleLengthRule:
    max_length: int

    def check(self, item: TieredParameterRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterRuleRequiredNotesRule:
    message: str

    def check(self, item: TieredParameterRule) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterRuleRequiredTitleRule:
    message: str

    def check(self, item: TieredParameterRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterRuleValidator:
    """Runs every rule of a tiered parameter rule."""

    rules: list[TieredParameterRuleRule]

    def validate(self, item: TieredParameterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredParameterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredParameterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_parameter_rule_validator() -> TieredParameterRuleValidator:
    return TieredParameterRuleValidator(
        rules=[TieredParameterRuleTitleLengthRule(max_length=120), TieredParameterRuleRequiredNotesRule(message="tiered parameter rule needs this field"), TieredParameterRuleRequiredTitleRule(message="tiered parameter rule needs this field")],
    )


class TieredParameterRuleStore(Protocol):
    """Keeps tiered parameter rules by code."""

    def find(self, code: str) -> TieredParameterRule | None: ...

    def save(self, item: TieredParameterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterRule]: ...


@dataclass
class MemoryTieredParameterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterRule]
    order: list[str]

    def find(self, code: str) -> TieredParameterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterRule) -> None:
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

    def list(self) -> list[TieredParameterRule]:
        out: list[TieredParameterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_rule_store() -> TieredParameterRuleStore:
    return MemoryTieredParameterRuleStore(items={}, order=[])


@dataclass
class CachedTieredParameterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterRuleStore
    entries: dict[str, TieredParameterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterRule]:
        return self.inner.list()


def new_cached_tiered_parameter_rule_store(
    inner: MemoryTieredParameterRuleStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterRuleStore:
    return CachedTieredParameterRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterRuleQuery:
    """Selects tiered parameter rules. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterRule]) -> list[TieredParameterRule]:
        matched: list[TieredParameterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_rules(
    store: TieredParameterRuleStore,
    query: TieredParameterRuleQuery,
) -> list[TieredParameterRule]:
    return query.apply(store.list())


class TieredParameterRuleModifier(Protocol):
    """One step of the tiered parameter rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredParameterRule, value: float) -> float: ...


@dataclass
class TieredParameterRuleAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: TieredParameterRule, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapTieredParameterRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredParameterRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredParameterRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredParameterRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredParameterRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredParameterRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredParameterRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredParameterRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterRuleEngine:
    """Runs the tiered parameter rule steps in order and keeps a trace of each."""

    steps: list[TieredParameterRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredParameterRule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredParameterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_parameter_rule_engine(flags: Registry) -> TieredParameterRuleEngine:
    return TieredParameterRuleEngine(
        steps=[TieredParameterRuleAttemptsOffsetAdjuster(weight=1.28), CapTieredParameterRuleAdjuster(cap=10915.0), RoundingTieredParameterRuleAdjuster(step=0.1), TieredTieredParameterRuleAdjuster(bounds=[833.0, 6260.0, 8398.0], rates=[1.17, 0.93, 0.92]), FlaggedTieredParameterRuleAdjuster(flags=flags, flag="tiered-parameter-rule-lenient", percent=0.1)],
        trace=[],
        floor=1.5,
        ceiling=10992.9,
    )


@dataclass
class TieredParameterRuleCoordinator:
    """Moves tiered parameter rules through their life cycle and keeps a journal of what it did."""

    store: TieredParameterRuleStore
    validator: TieredParameterRuleValidator
    clock: Clock
    journal: list[str]
    engine: TieredParameterRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredParameterRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredParameterRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter rule {code} not found")
        result = self.engine.run(item)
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


def new_tiered_parameter_rule_coordinator(
    store: TieredParameterRuleStore,
    clock: Clock,
    flags: Registry,
) -> TieredParameterRuleCoordinator:
    return TieredParameterRuleCoordinator(
        store=store,
        validator=default_tiered_parameter_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_parameter_rule_engine(flags),
    )


def probe_tiered_parameter_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-parameter-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_parameter_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def tiered_parameter_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
