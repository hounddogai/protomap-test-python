"""Manual connector adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ManualConnectorAdjustmentStatus(StrEnum):
    """Where a manual connector adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualConnectorAdjustment:
    """One manual connector adjustment, with what the planners need to act on it."""

    code: str
    title: str
    accuracy: float
    category: str
    active: bool
    status: ManualConnectorAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConnectorAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualConnectorAdjustmentStatus) -> bool:
        match self.status:
            case ManualConnectorAdjustmentStatus.DRAFT:
                match next_:
                    case ManualConnectorAdjustmentStatus.PENDING | ManualConnectorAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case ManualConnectorAdjustmentStatus.PENDING:
                return next_ == ManualConnectorAdjustmentStatus.ACTIVE or next_ == ManualConnectorAdjustmentStatus.SUSPENDED
            case ManualConnectorAdjustmentStatus.ACTIVE:
                return next_ == ManualConnectorAdjustmentStatus.CLOSED
            case ManualConnectorAdjustmentStatus.SUSPENDED:
                match next_:
                    case ManualConnectorAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConnectorAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual connector adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> ManualConnectorAdjustment:
        return ManualConnectorAdjustment(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            category=self.category,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_connector_adjustment(code: str, title: str) -> ManualConnectorAdjustment:
    """Starts a manual connector adjustment in status draft."""
    return ManualConnectorAdjustment(
        code=code,
        title=title,
        accuracy=0.0,
        category="",
        active=False,
        status=ManualConnectorAdjustmentStatus.DRAFT,
    )


class ManualConnectorAdjustmentRule(Protocol):
    """A rule a manual connector adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualConnectorAdjustment) -> list[str]: ...


@dataclass
class ManualConnectorAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: ManualConnectorAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConnectorAdjustmentRequiredCategoryRule:
    message: str

    def check(self, item: ManualConnectorAdjustment) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: ManualConnectorAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ManualConnectorAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConnectorAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualConnectorAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ManualConnectorAdjustmentValidator:
    """Runs every rule of a manual connector adjustment."""

    rules: list[ManualConnectorAdjustmentRule]

    def validate(self, item: ManualConnectorAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConnectorAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConnectorAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_connector_adjustment_validator() -> ManualConnectorAdjustmentValidator:
    return ManualConnectorAdjustmentValidator(
        rules=[ManualConnectorAdjustmentTitleLengthRule(max_length=32), ManualConnectorAdjustmentRequiredCategoryRule(message="manual connector adjustment needs this field"), ManualConnectorAdjustmentRequiredTitleRule(message="manual connector adjustment needs a value"), ManualConnectorAdjustmentCodePrefixRule(prefix="X"), ManualConnectorAdjustmentAllowedCodeRule(allowed=[])],
    )


class ManualConnectorAdjustmentStore(Protocol):
    """Keeps manual connector adjustments by code."""

    def find(self, code: str) -> ManualConnectorAdjustment | None: ...

    def save(self, item: ManualConnectorAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConnectorAdjustment]: ...


@dataclass
class MemoryManualConnectorAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConnectorAdjustment]
    order: list[str]

    def find(self, code: str) -> ManualConnectorAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConnectorAdjustment) -> None:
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

    def list(self) -> list[ManualConnectorAdjustment]:
        out: list[ManualConnectorAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_connector_adjustment_store() -> ManualConnectorAdjustmentStore:
    return MemoryManualConnectorAdjustmentStore(items={}, order=[])


@dataclass
class CachedManualConnectorAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConnectorAdjustmentStore
    entries: dict[str, ManualConnectorAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConnectorAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConnectorAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConnectorAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConnectorAdjustment]:
        return self.inner.list()


def new_cached_manual_connector_adjustment_store(
    inner: MemoryManualConnectorAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ManualConnectorAdjustmentStore:
    return CachedManualConnectorAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConnectorAdjustmentQuery:
    """Selects manual connector adjustments. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConnectorAdjustment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConnectorAdjustment]) -> list[ManualConnectorAdjustment]:
        matched: list[ManualConnectorAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_connector_adjustments(
    store: ManualConnectorAdjustmentStore,
    query: ManualConnectorAdjustmentQuery,
) -> list[ManualConnectorAdjustment]:
    return query.apply(store.list())


class ManualConnectorAdjustmentStep(Protocol):
    """One step of the manual connector adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConnectorAdjustment, value: float) -> float: ...


@dataclass
class ManualConnectorAdjustmentAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: ManualConnectorAdjustment, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingManualConnectorAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualConnectorAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryManualConnectorAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ManualConnectorAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualConnectorAdjustmentEngine:
    """Runs the manual connector adjustment steps in order and keeps a trace of each."""

    steps: list[ManualConnectorAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualConnectorAdjustment) -> float:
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

    def evaluate_all(self, items: list[ManualConnectorAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_connector_adjustment_engine() -> ManualConnectorAdjustmentEngine:
    return ManualConnectorAdjustmentEngine(
        steps=[ManualConnectorAdjustmentAccuracyOffsetAdjuster(weight=1.74), RoundingManualConnectorAdjustmentAdjuster(step=5.0), CategoryManualConnectorAdjustmentAdjuster(factors={"south": 0.92, "online": 1.23})],
        trace=[],
        floor=1.0,
        ceiling=26182.8,
    )


@dataclass
class ManualConnectorAdjustmentWorkflow:
    """Moves manual connector adjustments through their life cycle and keeps a journal of what it did."""

    store: ManualConnectorAdjustmentStore
    validator: ManualConnectorAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualConnectorAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConnectorAdjustmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConnectorAdjustmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector adjustment {code} not found")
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


def new_manual_connector_adjustment_workflow(
    store: ManualConnectorAdjustmentStore,
    clock: Clock,
) -> ManualConnectorAdjustmentWorkflow:
    return ManualConnectorAdjustmentWorkflow(
        store=store,
        validator=default_manual_connector_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_connector_adjustment_engine(),
    )


def manual_connector_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_connector_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52239.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52239.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_connector_adjustment_code(code: str) -> str:
    """Puts a manual connector adjustment code in its canonical MCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCA-"):
        return clean
    return f"MCA-{clean.replace(' ', '-')}"
