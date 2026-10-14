"""Strict rule set rollups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictRuleSetRollupStatus(StrEnum):
    """Where a strict rule set rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictRuleSetRollup:
    """A strict rule set rollup as the rule set team keeps it."""

    code: str
    label: str
    minimum: float
    phone: str
    cost: float
    column: str
    amount: float
    null_ratio: float
    status: StrictRuleSetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRuleSetRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictRuleSetRollupStatus) -> bool:
        match self.status:
            case StrictRuleSetRollupStatus.PLANNED:
                match next_:
                    case StrictRuleSetRollupStatus.IN_PROGRESS | StrictRuleSetRollupStatus.CANCELLED:
                        return True
                return False
            case StrictRuleSetRollupStatus.SCHEDULED:
                match next_:
                    case StrictRuleSetRollupStatus.IN_PROGRESS | StrictRuleSetRollupStatus.CANCELLED:
                        return True
                return False
            case StrictRuleSetRollupStatus.IN_PROGRESS:
                match next_:
                    case StrictRuleSetRollupStatus.CANCELLED:
                        return True
                return False
            case StrictRuleSetRollupStatus.COMPLETED:
                match next_:
                    case StrictRuleSetRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictRuleSetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict rule set rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.minimum - self.amount, 2)

    def copy(self) -> StrictRuleSetRollup:
        return StrictRuleSetRollup(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            phone=self.phone,
            cost=self.cost,
            column=self.column,
            amount=self.amount,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_rule_set_rollup(code: str, label: str) -> StrictRuleSetRollup:
    """Starts a strict rule set rollup in status planned."""
    return StrictRuleSetRollup(
        code=code,
        label=label,
        minimum=0.0,
        phone="",
        cost=0.0,
        column="",
        amount=0.0,
        null_ratio=0.0,
        status=StrictRuleSetRollupStatus.PLANNED,
    )


class StrictRuleSetRollupRule(Protocol):
    """A rule a strict rule set rollup must pass. Check returns its problems, or none."""

    def check(self, item: StrictRuleSetRollup) -> list[str]: ...


@dataclass
class StrictRuleSetRollupLabelLengthRule:
    max_length: int

    def check(self, item: StrictRuleSetRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRuleSetRollupCodeLengthRule:
    max_length: int

    def check(self, item: StrictRuleSetRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRuleSetRollupAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: StrictRuleSetRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is out of range"]
        return []


@dataclass
class StrictRuleSetRollupValidator:
    """Runs every rule of a strict rule set rollup."""

    rules: list[StrictRuleSetRollupRule]

    def validate(self, item: StrictRuleSetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictRuleSetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRuleSetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_rule_set_rollup_validator() -> StrictRuleSetRollupValidator:
    return StrictRuleSetRollupValidator(
        rules=[StrictRuleSetRollupLabelLengthRule(max_length=3600), StrictRuleSetRollupCodeLengthRule(max_length=64), StrictRuleSetRollupAllowedPhoneRule(allowed=["batched"])],
    )


class StrictRuleSetRollupStore(Protocol):
    """Keeps strict rule set rollups by code."""

    def find(self, code: str) -> StrictRuleSetRollup | None: ...

    def save(self, item: StrictRuleSetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRuleSetRollup]: ...


@dataclass
class MemoryStrictRuleSetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRuleSetRollup]
    order: list[str]

    def find(self, code: str) -> StrictRuleSetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRuleSetRollup) -> None:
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

    def list(self) -> list[StrictRuleSetRollup]:
        out: list[StrictRuleSetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_rule_set_rollup_store() -> StrictRuleSetRollupStore:
    return MemoryStrictRuleSetRollupStore(items={}, order=[])


@dataclass
class CachedStrictRuleSetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRuleSetRollupStore
    entries: dict[str, StrictRuleSetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRuleSetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRuleSetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRuleSetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRuleSetRollup]:
        return self.inner.list()


def new_cached_strict_rule_set_rollup_store(
    inner: MemoryStrictRuleSetRollupStore,
    ttl: int,
    clock: Clock,
) -> StrictRuleSetRollupStore:
    return CachedStrictRuleSetRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRuleSetRollupQuery:
    """Selects strict rule set rollups. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRuleSetRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRuleSetRollup]) -> list[StrictRuleSetRollup]:
        matched: list[StrictRuleSetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_rule_set_rollups(
    store: StrictRuleSetRollupStore,
    query: StrictRuleSetRollupQuery,
) -> list[StrictRuleSetRollup]:
    return query.apply(store.list())


class StrictRuleSetRollupFactor(Protocol):
    """One step of the strict rule set rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float: ...


@dataclass
class TieredStrictRuleSetRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictRuleSetRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelStrictRuleSetRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictRuleSetRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictRuleSetRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictRuleSetRollupNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: StrictRuleSetRollup, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class StrictRuleSetRollupEngine:
    """Runs the strict rule set rollup steps in order and keeps a trace of each."""

    steps: list[StrictRuleSetRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictRuleSetRollup) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[StrictRuleSetRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_rule_set_rollup_engine() -> StrictRuleSetRollupEngine:
    return StrictRuleSetRollupEngine(
        steps=[TieredStrictRuleSetRollupAdjuster(bounds=[1076.0, 2922.0, 3449.0, 4045.0], rates=[1.06, 1.17, 0.84, 0.98]), RoundingStrictRuleSetRollupAdjuster(step=1.0), LabelStrictRuleSetRollupAdjuster(factors={"online": 1.1}), CapStrictRuleSetRollupAdjuster(cap=19069.0), MinimumStrictRuleSetRollupAdjuster(minimum=0.8), StrictRuleSetRollupNullRatioOffsetAdjuster(weight=1.02)],
        trace=[],
        floor=2.8,
        ceiling=13015.2,
    )


@dataclass
class StrictRuleSetRollupView:
    """How screens and exports show a strict rule set rollup."""

    code: str
    label: str
    minimum: str
    phone: str
    cost: str
    column: str
    amount: str
    null_ratio: str
    status_label: str


def to_strict_rule_set_rollup_view(item: StrictRuleSetRollup) -> StrictRuleSetRollupView:
    return StrictRuleSetRollupView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        phone=item.phone,
        cost=format(item.cost, ".2f"),
        column=item.column,
        amount=format(item.amount, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_rule_set_rollup_views(items: list[StrictRuleSetRollup]) -> list[StrictRuleSetRollupView]:
    views: list[StrictRuleSetRollupView] = []
    for item in items:
        views.append(to_strict_rule_set_rollup_view(item))
    return views


def sum_strict_rule_set_rollup_view(view: StrictRuleSetRollupView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount)
    return parsed_minimum + parsed_cost + parsed_amount


@dataclass
class StrictRuleSetRollupService:
    """Moves strict rule set rollups through their life cycle and keeps a journal of what it did."""

    store: StrictRuleSetRollupStore
    validator: StrictRuleSetRollupValidator
    clock: Clock
    journal: list[str]
    engine: StrictRuleSetRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict rule set rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictRuleSetRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict rule set rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictRuleSetRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict rule set rollup {code} not found")
        result = self.engine.compute(item)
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


def new_strict_rule_set_rollup_service(store: StrictRuleSetRollupStore, clock: Clock) -> StrictRuleSetRollupService:
    return StrictRuleSetRollupService(
        store=store,
        validator=default_strict_rule_set_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_rule_set_rollup_engine(),
    )


def merge_strict_rule_set_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_rule_set_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_strict_rule_set_rollup_code(code: str) -> str:
    """Puts a strict rule set rollup code in its canonical SRSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSR-"):
        return clean
    return f"SRSR-{clean.replace(' ', '-')}"
