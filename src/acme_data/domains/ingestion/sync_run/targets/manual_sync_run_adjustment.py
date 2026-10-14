"""Manual sync run adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ManualSyncRunAdjustmentStatus(StrEnum):
    """Where a manual sync run adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualSyncRunAdjustment:
    """One manual sync run adjustment, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    attributes: dict[str, str]
    category: str
    budget: float
    attempts: int
    country: str
    feature_name: str
    dataset_id: str
    status: ManualSyncRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSyncRunAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualSyncRunAdjustmentStatus) -> bool:
        match self.status:
            case ManualSyncRunAdjustmentStatus.DRAFT:
                match next_:
                    case ManualSyncRunAdjustmentStatus.PENDING | ManualSyncRunAdjustmentStatus.CLOSED:
                        return True
                return False
            case ManualSyncRunAdjustmentStatus.PENDING:
                return next_ == ManualSyncRunAdjustmentStatus.SUSPENDED or next_ == ManualSyncRunAdjustmentStatus.CLOSED
            case ManualSyncRunAdjustmentStatus.ACTIVE:
                match next_:
                    case ManualSyncRunAdjustmentStatus.SUSPENDED | ManualSyncRunAdjustmentStatus.CLOSED:
                        return True
                return False
            case ManualSyncRunAdjustmentStatus.SUSPENDED:
                match next_:
                    case ManualSyncRunAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualSyncRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual sync run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.grace_days) - self.budget, 2)

    def copy(self) -> ManualSyncRunAdjustment:
        return ManualSyncRunAdjustment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            attributes=self.attributes,
            category=self.category,
            budget=self.budget,
            attempts=self.attempts,
            country=self.country,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_sync_run_adjustment(code: str, label: str) -> ManualSyncRunAdjustment:
    """Starts a manual sync run adjustment in status draft."""
    return ManualSyncRunAdjustment(
        code=code,
        label=label,
        grace_days=0,
        attributes={},
        category="",
        budget=0.0,
        attempts=0,
        country="",
        feature_name="",
        dataset_id="",
        status=ManualSyncRunAdjustmentStatus.DRAFT,
    )


class ManualSyncRunAdjustmentRule(Protocol):
    """A rule a manual sync run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualSyncRunAdjustment) -> list[str]: ...


@dataclass
class ManualSyncRunAdjustmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ManualSyncRunAdjustment) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ManualSyncRunAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: ManualSyncRunAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSyncRunAdjustmentLabelLengthRule:
    max_length: int

    def check(self, item: ManualSyncRunAdjustment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSyncRunAdjustmentRequiredCountryRule:
    message: str

    def check(self, item: ManualSyncRunAdjustment) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSyncRunAdjustmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualSyncRunAdjustment) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualSyncRunAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: ManualSyncRunAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSyncRunAdjustmentValidator:
    """Runs every rule of a manual sync run adjustment."""

    rules: list[ManualSyncRunAdjustmentRule]

    def validate(self, item: ManualSyncRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualSyncRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSyncRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_sync_run_adjustment_validator() -> ManualSyncRunAdjustmentValidator:
    return ManualSyncRunAdjustmentValidator(
        rules=[ManualSyncRunAdjustmentAttemptsRangeRule(min=1000, max=3600), ManualSyncRunAdjustmentRequiredLabelRule(message="manual sync run adjustment needs an entry"), ManualSyncRunAdjustmentLabelLengthRule(max_length=32), ManualSyncRunAdjustmentRequiredCountryRule(message="manual sync run adjustment needs a value"), ManualSyncRunAdjustmentGraceDaysRangeRule(min=32, max=120), ManualSyncRunAdjustmentRequiredCodeRule(message="manual sync run adjustment needs a value")],
    )


class ManualSyncRunAdjustmentStore(Protocol):
    """Keeps manual sync run adjustments by code."""

    def find(self, code: str) -> ManualSyncRunAdjustment | None: ...

    def save(self, item: ManualSyncRunAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSyncRunAdjustment]: ...


@dataclass
class MemoryManualSyncRunAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSyncRunAdjustment]
    order: list[str]

    def find(self, code: str) -> ManualSyncRunAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSyncRunAdjustment) -> None:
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

    def list(self) -> list[ManualSyncRunAdjustment]:
        out: list[ManualSyncRunAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_sync_run_adjustment_store() -> ManualSyncRunAdjustmentStore:
    return MemoryManualSyncRunAdjustmentStore(items={}, order=[])


@dataclass
class CachedManualSyncRunAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSyncRunAdjustmentStore
    entries: dict[str, ManualSyncRunAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSyncRunAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSyncRunAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSyncRunAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSyncRunAdjustment]:
        return self.inner.list()


def new_cached_manual_sync_run_adjustment_store(
    inner: MemoryManualSyncRunAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ManualSyncRunAdjustmentStore:
    return CachedManualSyncRunAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSyncRunAdjustmentQuery:
    """Selects manual sync run adjustments. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSyncRunAdjustment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSyncRunAdjustment]) -> list[ManualSyncRunAdjustment]:
        matched: list[ManualSyncRunAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_sync_run_adjustments(
    store: ManualSyncRunAdjustmentStore,
    query: ManualSyncRunAdjustmentQuery,
) -> list[ManualSyncRunAdjustment]:
    return query.apply(store.list())


class ManualSyncRunAdjustmentStep(Protocol):
    """One step of the manual sync run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSyncRunAdjustment, value: float) -> float: ...


@dataclass
class CategoryManualSyncRunAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ManualSyncRunAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualSyncRunAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualSyncRunAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualSyncRunAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualSyncRunAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualSyncRunAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualSyncRunAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualSyncRunAdjustmentEngine:
    """Runs the manual sync run adjustment steps in order and keeps a trace of each."""

    steps: list[ManualSyncRunAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualSyncRunAdjustment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ManualSyncRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_sync_run_adjustment_engine() -> ManualSyncRunAdjustmentEngine:
    return ManualSyncRunAdjustmentEngine(
        steps=[CategoryManualSyncRunAdjustmentAdjuster(factors={"west": 1.31}), MinimumManualSyncRunAdjustmentAdjuster(minimum=2.8), PercentManualSyncRunAdjustmentAdjuster(percent=15.7), RoundingManualSyncRunAdjustmentAdjuster(step=0.05)],
        trace=[],
        floor=2.2,
        ceiling=32355.6,
    )


@dataclass
class ManualSyncRunAdjustmentDesk:
    """Moves manual sync run adjustments through their life cycle and keeps a journal of what it did."""

    store: ManualSyncRunAdjustmentStore
    validator: ManualSyncRunAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualSyncRunAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual sync run adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSyncRunAdjustmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual sync run adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSyncRunAdjustmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual sync run adjustment {code} not found")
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


def new_manual_sync_run_adjustment_desk(
    store: ManualSyncRunAdjustmentStore,
    clock: Clock,
) -> ManualSyncRunAdjustmentDesk:
    return ManualSyncRunAdjustmentDesk(
        store=store,
        validator=default_manual_sync_run_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_sync_run_adjustment_engine(),
    )


def manual_sync_run_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_sync_run_adjustment_code(code: str) -> str:
    """Puts a manual sync run adjustment code in its canonical MSRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSRA-"):
        return clean
    return f"MSRA-{clean.replace(' ', '-')}"
