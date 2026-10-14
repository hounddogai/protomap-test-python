"""Warehouse credit scores: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WarehouseCreditScoreStatus(StrEnum):
    """Where a warehouse credit score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WarehouseCreditScore:
    """The record of a warehouse credit score and its current status."""

    code: str
    label: str
    source: str
    cost: float
    drift: float
    ceiling: float
    attributes: dict[str, str]
    ratio: float
    budget: float
    maximum: float
    partition: str
    status: WarehouseCreditScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditScoreStatus) -> bool:
        match self.status:
            case WarehouseCreditScoreStatus.REQUESTED:
                match next_:
                    case WarehouseCreditScoreStatus.GRANTED:
                        return True
                return False
            case WarehouseCreditScoreStatus.GRANTED:
                return next_ == WarehouseCreditScoreStatus.EXPIRED
            case WarehouseCreditScoreStatus.REVOKED:
                match next_:
                    case WarehouseCreditScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.budget + self.ceiling, 2)

    def copy(self) -> WarehouseCreditScore:
        return WarehouseCreditScore(
            code=self.code,
            label=self.label,
            source=self.source,
            cost=self.cost,
            drift=self.drift,
            ceiling=self.ceiling,
            attributes=self.attributes,
            ratio=self.ratio,
            budget=self.budget,
            maximum=self.maximum,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_warehouse_credit_score(code: str, label: str) -> WarehouseCreditScore:
    """Starts a warehouse credit score in status requested."""
    return WarehouseCreditScore(
        code=code,
        label=label,
        source="",
        cost=0.0,
        drift=0.0,
        ceiling=0.0,
        attributes={},
        ratio=0.0,
        budget=0.0,
        maximum=0.0,
        partition="",
        status=WarehouseCreditScoreStatus.REQUESTED,
    )


class WarehouseCreditScoreRule(Protocol):
    """A rule a warehouse credit score must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditScore) -> list[str]: ...


@dataclass
class WarehouseCreditScoreCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditScore) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditScoreCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditScore) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditScore) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditScoreValidator:
    """Runs every rule of a warehouse credit score."""

    rules: list[WarehouseCreditScoreRule]

    def validate(self, item: WarehouseCreditScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_score_validator() -> WarehouseCreditScoreValidator:
    return WarehouseCreditScoreValidator(
        rules=[WarehouseCreditScoreCodeLengthRule(max_length=32), WarehouseCreditScoreRatioRangeRule(min=3.7, max=3390.7), WarehouseCreditScoreCeilingRangeRule(min=4.8, max=4300.8), WarehouseCreditScoreDriftRangeRule(min=6.2, max=4286.7)],
    )


class WarehouseCreditScoreStore(Protocol):
    """Keeps warehouse credit scores by code."""

    def find(self, code: str) -> WarehouseCreditScore | None: ...

    def save(self, item: WarehouseCreditScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditScore]: ...


@dataclass
class MemoryWarehouseCreditScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditScore]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditScore) -> None:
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

    def list(self) -> list[WarehouseCreditScore]:
        out: list[WarehouseCreditScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_score_store() -> WarehouseCreditScoreStore:
    return MemoryWarehouseCreditScoreStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditScoreStore
    entries: dict[str, WarehouseCreditScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditScore]:
        return self.inner.list()


def new_cached_warehouse_credit_score_store(
    inner: MemoryWarehouseCreditScoreStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditScoreStore:
    return CachedWarehouseCreditScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditScoreQuery:
    """Selects warehouse credit scores. Empty fields match all."""

    source: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditScore]) -> list[WarehouseCreditScore]:
        matched: list[WarehouseCreditScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_scores(
    store: WarehouseCreditScoreStore,
    query: WarehouseCreditScoreQuery,
) -> list[WarehouseCreditScore]:
    return query.apply(store.list())


class WarehouseCreditScoreModifier(Protocol):
    """One step of the warehouse credit score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditScore, value: float) -> float: ...


@dataclass
class CapWarehouseCreditScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWarehouseCreditScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWarehouseCreditScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WarehouseCreditScoreEngine:
    """Runs the warehouse credit score steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditScore) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[WarehouseCreditScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_score_engine() -> WarehouseCreditScoreEngine:
    return WarehouseCreditScoreEngine(
        steps=[CapWarehouseCreditScoreAdjuster(cap=17238.0), MinimumWarehouseCreditScoreAdjuster(minimum=33.2), TieredWarehouseCreditScoreAdjuster(bounds=[1061.0, 2942.0, 5658.0, 8478.0], rates=[1.15, 1.15, 1.06, 1.0])],
        trace=[],
        floor=3.9,
        ceiling=15564.0,
    )


@dataclass
class WarehouseCreditScoreWorkflow:
    """Moves warehouse credit scores through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditScoreStore
    validator: WarehouseCreditScoreValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit score {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit score {code} not found")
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


def new_warehouse_credit_score_workflow(
    store: WarehouseCreditScoreStore,
    clock: Clock,
) -> WarehouseCreditScoreWorkflow:
    return WarehouseCreditScoreWorkflow(
        store=store,
        validator=default_warehouse_credit_score_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_score_engine(),
    )


def warehouse_credit_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_warehouse_credit_score(score: float) -> str:
    """Names the band a warehouse credit score score falls in."""
    if score < 4.7:
        return "ok"
    if score < 18.1:
        return "watch"
    return "low"


def warehouse_credit_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
