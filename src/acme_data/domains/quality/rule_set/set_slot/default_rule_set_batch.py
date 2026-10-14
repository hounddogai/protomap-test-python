"""Default rule set batches: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultRuleSetBatchStatus(StrEnum):
    """Where a default rule set batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultRuleSetBatch:
    """One default rule set batch, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    owner_team: str
    timezone: str
    locale: str
    reviewer: str
    currency: str
    score: float
    status: DefaultRuleSetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRuleSetBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultRuleSetBatchStatus) -> bool:
        match self.status:
            case DefaultRuleSetBatchStatus.REQUESTED:
                return next_ == DefaultRuleSetBatchStatus.GRANTED or next_ == DefaultRuleSetBatchStatus.REVOKED
            case DefaultRuleSetBatchStatus.GRANTED:
                match next_:
                    case DefaultRuleSetBatchStatus.REVOKED | DefaultRuleSetBatchStatus.EXPIRED:
                        return True
                return False
            case DefaultRuleSetBatchStatus.REVOKED:
                match next_:
                    case DefaultRuleSetBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultRuleSetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rule set batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> DefaultRuleSetBatch:
        return DefaultRuleSetBatch(
            code=self.code,
            label=self.label,
            unit=self.unit,
            owner_team=self.owner_team,
            timezone=self.timezone,
            locale=self.locale,
            reviewer=self.reviewer,
            currency=self.currency,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_rule_set_batch(code: str, label: str) -> DefaultRuleSetBatch:
    """Starts a default rule set batch in status requested."""
    return DefaultRuleSetBatch(
        code=code,
        label=label,
        unit="",
        owner_team="",
        timezone="",
        locale="",
        reviewer="",
        currency="",
        score=0.0,
        status=DefaultRuleSetBatchStatus.REQUESTED,
    )


class DefaultRuleSetBatchRule(Protocol):
    """A rule a default rule set batch must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRuleSetBatch) -> list[str]: ...


@dataclass
class DefaultRuleSetBatchLabelLengthRule:
    max_length: int

    def check(self, item: DefaultRuleSetBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRuleSetBatchRequiredOwnerTeamRule:
    message: str

    def check(self, item: DefaultRuleSetBatch) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetBatchRequiredLabelRule:
    message: str

    def check(self, item: DefaultRuleSetBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetBatchValidator:
    """Runs every rule of a default rule set batch."""

    rules: list[DefaultRuleSetBatchRule]

    def validate(self, item: DefaultRuleSetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultRuleSetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRuleSetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rule_set_batch_validator() -> DefaultRuleSetBatchValidator:
    return DefaultRuleSetBatchValidator(
        rules=[DefaultRuleSetBatchLabelLengthRule(max_length=32), DefaultRuleSetBatchRequiredOwnerTeamRule(message="default rule set batch needs a value"), DefaultRuleSetBatchRequiredLabelRule(message="default rule set batch needs a value")],
    )


class DefaultRuleSetBatchStore(Protocol):
    """Keeps default rule set batches by code."""

    def find(self, code: str) -> DefaultRuleSetBatch | None: ...

    def save(self, item: DefaultRuleSetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRuleSetBatch]: ...


@dataclass
class MemoryDefaultRuleSetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRuleSetBatch]
    order: list[str]

    def find(self, code: str) -> DefaultRuleSetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRuleSetBatch) -> None:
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

    def list(self) -> list[DefaultRuleSetBatch]:
        out: list[DefaultRuleSetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rule_set_batch_store() -> DefaultRuleSetBatchStore:
    return MemoryDefaultRuleSetBatchStore(items={}, order=[])


@dataclass
class CachedDefaultRuleSetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRuleSetBatchStore
    entries: dict[str, DefaultRuleSetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRuleSetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRuleSetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRuleSetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRuleSetBatch]:
        return self.inner.list()


def new_cached_default_rule_set_batch_store(
    inner: MemoryDefaultRuleSetBatchStore,
    ttl: int,
    clock: Clock,
) -> DefaultRuleSetBatchStore:
    return CachedDefaultRuleSetBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRuleSetBatchQuery:
    """Selects default rule set batches. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRuleSetBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRuleSetBatch]) -> list[DefaultRuleSetBatch]:
        matched: list[DefaultRuleSetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rule_set_batches(
    store: DefaultRuleSetBatchStore,
    query: DefaultRuleSetBatchQuery,
) -> list[DefaultRuleSetBatch]:
    return query.apply(store.list())


class DefaultRuleSetBatchStep(Protocol):
    """One step of the default rule set batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultRuleSetBatch, value: float) -> float: ...


@dataclass
class RoundingDefaultRuleSetBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultRuleSetBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultRuleSetBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultRuleSetBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitDefaultRuleSetBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: DefaultRuleSetBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultRuleSetBatchEngine:
    """Runs the default rule set batch steps in order and keeps a trace of each."""

    steps: list[DefaultRuleSetBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultRuleSetBatch) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultRuleSetBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_rule_set_batch_engine() -> DefaultRuleSetBatchEngine:
    return DefaultRuleSetBatchEngine(
        steps=[RoundingDefaultRuleSetBatchAdjuster(step=0.05), PercentDefaultRuleSetBatchAdjuster(percent=13.6), UnitDefaultRuleSetBatchAdjuster(factors={"west": 0.8})],
        trace=[],
        floor=4.5,
        ceiling=5372.9,
    )


@dataclass
class DefaultRuleSetBatchView:
    """How screens and exports show a default rule set batch."""

    code_text: str
    label: str
    unit: str
    owner_team_text: str
    timezone: str
    locale: str
    reviewer_text: str
    currency: str
    score: str
    status_label: str


def to_default_rule_set_batch_view(item: DefaultRuleSetBatch) -> DefaultRuleSetBatchView:
    return DefaultRuleSetBatchView(
        code_text=item.code,
        label=item.label,
        unit=item.unit,
        owner_team_text=item.owner_team,
        timezone=item.timezone,
        locale=item.locale,
        reviewer_text=item.reviewer,
        currency=item.currency,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_rule_set_batch_views(items: list[DefaultRuleSetBatch]) -> list[DefaultRuleSetBatchView]:
    views: list[DefaultRuleSetBatchView] = []
    for item in items:
        views.append(to_default_rule_set_batch_view(item))
    return views


def sum_default_rule_set_batch_view(view: DefaultRuleSetBatchView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class DefaultRuleSetBatchManager:
    """Moves default rule set batches through their life cycle and keeps a journal of what it did."""

    store: DefaultRuleSetBatchStore
    validator: DefaultRuleSetBatchValidator
    clock: Clock
    journal: list[str]
    engine: DefaultRuleSetBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rule set batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultRuleSetBatchStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rule set batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultRuleSetBatchStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default rule set batch {code} not found")
        result = self.engine.run(item)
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


def new_default_rule_set_batch_manager(store: DefaultRuleSetBatchStore, clock: Clock) -> DefaultRuleSetBatchManager:
    return DefaultRuleSetBatchManager(
        store=store,
        validator=default_default_rule_set_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_default_rule_set_batch_engine(),
    )


def default_rule_set_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def default_rule_set_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_rule_set_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_rule_set_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85643.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85643.0:
            break
        spent += amount
        accepted += 1
    return accepted
