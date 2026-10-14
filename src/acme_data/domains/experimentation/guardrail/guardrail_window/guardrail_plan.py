"""Guardrail plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GuardrailPlanStatus(StrEnum):
    """Where a guardrail plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailPlan:
    """The record of a guardrail plan and its current status."""

    code: str
    name: str
    batch_size: int
    region: str
    notes: str
    status: GuardrailPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailPlanStatus) -> bool:
        match self.status:
            case GuardrailPlanStatus.PLANNED:
                return next_ == GuardrailPlanStatus.SCHEDULED
            case GuardrailPlanStatus.SCHEDULED:
                match next_:
                    case GuardrailPlanStatus.COMPLETED:
                        return True
                return False
            case GuardrailPlanStatus.IN_PROGRESS:
                return next_ == GuardrailPlanStatus.COMPLETED
            case GuardrailPlanStatus.COMPLETED:
                return next_ == GuardrailPlanStatus.CANCELLED
        return False

    def move_to(self, next_: GuardrailPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'guardrail plan'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> GuardrailPlan:
        return GuardrailPlan(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            region=self.region,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_guardrail_plan(code: str, name: str) -> GuardrailPlan:
    """Starts a guardrail plan in status planned."""
    return GuardrailPlan(
        code=code,
        name=name,
        batch_size=0,
        region="",
        notes="",
        status=GuardrailPlanStatus.PLANNED,
    )


class GuardrailPlanRule(Protocol):
    """A rule a guardrail plan must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailPlan) -> list[str]: ...


@dataclass
class GuardrailPlanCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailPlan) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailPlanRequiredRegionRule:
    message: str

    def check(self, item: GuardrailPlan) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailPlanValidator:
    """Runs every rule of a guardrail plan."""

    rules: list[GuardrailPlanRule]

    def validate(self, item: GuardrailPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_plan_validator() -> GuardrailPlanValidator:
    return GuardrailPlanValidator(
        rules=[GuardrailPlanCodeLengthRule(max_length=16), GuardrailPlanBatchSizeRangeRule(min=1000, max=3600), GuardrailPlanRequiredRegionRule(message="guardrail plan needs this field")],
    )


class GuardrailPlanStore(Protocol):
    """Keeps guardrail plans by code."""

    def find(self, code: str) -> GuardrailPlan | None: ...

    def save(self, item: GuardrailPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailPlan]: ...


@dataclass
class MemoryGuardrailPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailPlan]
    order: list[str]

    def find(self, code: str) -> GuardrailPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailPlan) -> None:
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

    def list(self) -> list[GuardrailPlan]:
        out: list[GuardrailPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_plan_store() -> GuardrailPlanStore:
    return MemoryGuardrailPlanStore(items={}, order=[])


@dataclass
class CachedGuardrailPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailPlanStore
    entries: dict[str, GuardrailPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailPlan]:
        return self.inner.list()


def new_cached_guardrail_plan_store(inner: MemoryGuardrailPlanStore, ttl: int, clock: Clock) -> GuardrailPlanStore:
    return CachedGuardrailPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailPlanQuery:
    """Selects guardrail plans. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailPlan) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailPlan]) -> list[GuardrailPlan]:
        matched: list[GuardrailPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_plans(store: GuardrailPlanStore, query: GuardrailPlanQuery) -> list[GuardrailPlan]:
    return query.apply(store.list())


class GuardrailPlanFactor(Protocol):
    """One step of the guardrail plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailPlan, value: float) -> float: ...


@dataclass
class RoundingGuardrailPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GuardrailPlanBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: GuardrailPlan, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class RegionGuardrailPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GuardrailPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GuardrailPlanEngine:
    """Runs the guardrail plan steps in order and keeps a trace of each."""

    steps: list[GuardrailPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GuardrailPlan) -> float:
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

    def evaluate_all(self, items: list[GuardrailPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_guardrail_plan_engine() -> GuardrailPlanEngine:
    return GuardrailPlanEngine(
        steps=[RoundingGuardrailPlanAdjuster(step=0.5), GuardrailPlanBatchSizeOffsetAdjuster(weight=0.12), RegionGuardrailPlanAdjuster(factors={"south": 0.96})],
        trace=[],
        floor=2.4,
        ceiling=1945.6,
    )


@dataclass
class GuardrailPlanView:
    """How screens and exports show a guardrail plan."""

    code: str
    name_text: str
    batch_size: str
    region_text: str
    notes: str
    status_label: str


def to_guardrail_plan_view(item: GuardrailPlan) -> GuardrailPlanView:
    return GuardrailPlanView(
        code=item.code,
        name_text=item.name,
        batch_size=str(item.batch_size),
        region_text=truncate(item.region, 80),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_plan_views(items: list[GuardrailPlan]) -> list[GuardrailPlanView]:
    views: list[GuardrailPlanView] = []
    for item in items:
        views.append(to_guardrail_plan_view(item))
    return views


def sum_guardrail_plan_view(view: GuardrailPlanView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class GuardrailPlanCoordinator:
    """Moves guardrail plans through their life cycle and keeps a journal of what it did."""

    store: GuardrailPlanStore
    validator: GuardrailPlanValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailPlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailPlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_guardrail_plan_coordinator(store: GuardrailPlanStore, clock: Clock) -> GuardrailPlanCoordinator:
    return GuardrailPlanCoordinator(
        store=store,
        validator=default_guardrail_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_plan_engine(),
    )


def normalize_guardrail_plan_code(code: str) -> str:
    """Puts a guardrail plan code in its canonical GP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GP-"):
        return clean
    return f"GP-{clean.replace(' ', '-')}"


def guardrail_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
