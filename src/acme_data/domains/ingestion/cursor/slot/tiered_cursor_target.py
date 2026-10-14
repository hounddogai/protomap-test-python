"""Tiered cursor targets: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TieredCursorTargetStatus(StrEnum):
    """Where a tiered cursor target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredCursorTarget:
    """The record of a tiered cursor target and its current status."""

    code: str
    name: str
    ceiling: float
    amount: float
    version: int
    updated_at: int
    floor_value: float
    drift: float
    column: str
    model_id: str
    minimum: float
    status: TieredCursorTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCursorTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredCursorTargetStatus) -> bool:
        match self.status:
            case TieredCursorTargetStatus.PROPOSED:
                match next_:
                    case TieredCursorTargetStatus.APPROVED | TieredCursorTargetStatus.REJECTED:
                        return True
                return False
            case TieredCursorTargetStatus.APPROVED:
                match next_:
                    case TieredCursorTargetStatus.REJECTED | TieredCursorTargetStatus.WITHDRAWN:
                        return True
                return False
            case TieredCursorTargetStatus.REJECTED:
                return next_ == TieredCursorTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredCursorTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cursor target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'tiered cursor target'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.amount + self.floor_value, 2)

    def copy(self) -> TieredCursorTarget:
        return TieredCursorTarget(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            amount=self.amount,
            version=self.version,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            drift=self.drift,
            column=self.column,
            model_id=self.model_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_cursor_target(code: str, name: str) -> TieredCursorTarget:
    """Starts a tiered cursor target in status proposed."""
    return TieredCursorTarget(
        code=code,
        name=name,
        ceiling=0.0,
        amount=0.0,
        version=0,
        updated_at=0,
        floor_value=0.0,
        drift=0.0,
        column="",
        model_id="",
        minimum=0.0,
        status=TieredCursorTargetStatus.PROPOSED,
    )


class TieredCursorTargetRule(Protocol):
    """A rule a tiered cursor target must pass. Check returns its problems, or none."""

    def check(self, item: TieredCursorTarget) -> list[str]: ...


@dataclass
class TieredCursorTargetColumnLengthRule:
    max_length: int

    def check(self, item: TieredCursorTarget) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCursorTargetVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredCursorTarget) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class TieredCursorTargetAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredCursorTarget) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCursorTargetUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredCursorTarget) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class TieredCursorTargetRequiredModelIdRule:
    message: str

    def check(self, item: TieredCursorTarget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCursorTargetValidator:
    """Runs every rule of a tiered cursor target."""

    rules: list[TieredCursorTargetRule]

    def validate(self, item: TieredCursorTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCursorTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCursorTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cursor_target_validator() -> TieredCursorTargetValidator:
    return TieredCursorTargetValidator(
        rules=[TieredCursorTargetColumnLengthRule(max_length=3600), TieredCursorTargetVersionRangeRule(min=16, max=1000), TieredCursorTargetAmountRangeRule(min=8.1, max=4303.2), TieredCursorTargetUpdatedAtRangeRule(min=16, max=120), TieredCursorTargetRequiredModelIdRule(message="tiered cursor target needs an entry")],
    )


class TieredCursorTargetStore(Protocol):
    """Keeps tiered cursor targets by code."""

    def find(self, code: str) -> TieredCursorTarget | None: ...

    def save(self, item: TieredCursorTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCursorTarget]: ...


@dataclass
class MemoryTieredCursorTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCursorTarget]
    order: list[str]

    def find(self, code: str) -> TieredCursorTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCursorTarget) -> None:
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

    def list(self) -> list[TieredCursorTarget]:
        out: list[TieredCursorTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cursor_target_store() -> TieredCursorTargetStore:
    return MemoryTieredCursorTargetStore(items={}, order=[])


@dataclass
class CachedTieredCursorTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCursorTargetStore
    entries: dict[str, TieredCursorTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCursorTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCursorTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCursorTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCursorTarget]:
        return self.inner.list()


def new_cached_tiered_cursor_target_store(
    inner: MemoryTieredCursorTargetStore,
    ttl: int,
    clock: Clock,
) -> TieredCursorTargetStore:
    return CachedTieredCursorTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCursorTargetQuery:
    """Selects tiered cursor targets. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCursorTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCursorTarget]) -> list[TieredCursorTarget]:
        matched: list[TieredCursorTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cursor_targets(
    store: TieredCursorTargetStore,
    query: TieredCursorTargetQuery,
) -> list[TieredCursorTarget]:
    return query.apply(store.list())


class TieredCursorTargetStep(Protocol):
    """One step of the tiered cursor target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCursorTarget, value: float) -> float: ...


@dataclass
class PercentTieredCursorTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCursorTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredCursorTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCursorTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredCursorTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCursorTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameTieredCursorTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredCursorTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCursorTargetEngine:
    """Runs the tiered cursor target steps in order and keeps a trace of each."""

    steps: list[TieredCursorTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredCursorTarget) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCursorTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_cursor_target_engine() -> TieredCursorTargetEngine:
    return TieredCursorTargetEngine(
        steps=[PercentTieredCursorTargetAdjuster(percent=23.9), TieredTieredCursorTargetAdjuster(bounds=[1322.0, 2222.0, 8526.0], rates=[0.92, 0.83, 1.06]), RoundingTieredCursorTargetAdjuster(step=5.0), NameTieredCursorTargetAdjuster(factors={"central": 0.75})],
        trace=[],
        floor=1.1,
        ceiling=77785.6,
    )


@dataclass
class TieredCursorTargetView:
    """How screens and exports show a tiered cursor target."""

    code: str
    name: str
    ceiling_text: str
    amount_text: str
    version_text: str
    updated_at: str
    floor_value_text: str
    drift: str
    column: str
    model_id: str
    minimum_text: str
    status_label: str


def to_tiered_cursor_target_view(item: TieredCursorTarget) -> TieredCursorTargetView:
    return TieredCursorTargetView(
        code=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        amount_text=format(item.amount, ".2f"),
        version_text=str(item.version),
        updated_at=str(item.updated_at),
        floor_value_text=format(item.floor_value, ".2f"),
        drift=format(item.drift, ".2f"),
        column=item.column,
        model_id=truncate(item.model_id, 40),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cursor_target_views(items: list[TieredCursorTarget]) -> list[TieredCursorTargetView]:
    views: list[TieredCursorTargetView] = []
    for item in items:
        views.append(to_tiered_cursor_target_view(item))
    return views


def sum_tiered_cursor_target_view(view: TieredCursorTargetView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_amount = float(view.amount_text)
    parsed_version = int(view.version_text)
    return parsed_ceiling + parsed_amount + float(parsed_version)


@dataclass
class TieredCursorTargetDesk:
    """Moves tiered cursor targets through their life cycle and keeps a journal of what it did."""

    store: TieredCursorTargetStore
    validator: TieredCursorTargetValidator
    clock: Clock
    journal: list[str]
    engine: TieredCursorTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cursor target {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredCursorTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cursor target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredCursorTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered cursor target {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_cursor_target_desk(store: TieredCursorTargetStore, clock: Clock) -> TieredCursorTargetDesk:
    return TieredCursorTargetDesk(
        store=store,
        validator=default_tiered_cursor_target_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_cursor_target_engine(),
    )


def tiered_cursor_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def tiered_cursor_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 484.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 484.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_cursor_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_cursor_target(score: float) -> str:
    """Names the band a tiered cursor target score falls in."""
    if score < 76.4:
        return "medium"
    if score < 89.1:
        return "low"
    return "watch"
