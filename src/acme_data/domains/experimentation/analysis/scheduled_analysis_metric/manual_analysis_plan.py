"""Manual analysis plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualAnalysisPlanStatus(StrEnum):
    """Where a manual analysis plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualAnalysisPlan:
    """The record of a manual analysis plan and its current status."""

    code: str
    name: str
    amount: float
    weight: float
    capacity: int
    visible: bool
    owner_team: str
    column: str
    status: ManualAnalysisPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisPlanStatus) -> bool:
        match self.status:
            case ManualAnalysisPlanStatus.DRAFT:
                return next_ == ManualAnalysisPlanStatus.CLOSED
            case ManualAnalysisPlanStatus.PENDING:
                return next_ == ManualAnalysisPlanStatus.SUSPENDED
            case ManualAnalysisPlanStatus.ACTIVE:
                match next_:
                    case ManualAnalysisPlanStatus.SUSPENDED:
                        return True
                return False
            case ManualAnalysisPlanStatus.SUSPENDED:
                match next_:
                    case ManualAnalysisPlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAnalysisPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.capacity) - self.weight, 2)

    def copy(self) -> ManualAnalysisPlan:
        return ManualAnalysisPlan(
            code=self.code,
            name=self.name,
            amount=self.amount,
            weight=self.weight,
            capacity=self.capacity,
            visible=self.visible,
            owner_team=self.owner_team,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_analysis_plan(code: str, name: str) -> ManualAnalysisPlan:
    """Starts a manual analysis plan in status draft."""
    return ManualAnalysisPlan(
        code=code,
        name=name,
        amount=0.0,
        weight=0.0,
        capacity=0,
        visible=False,
        owner_team="",
        column="",
        status=ManualAnalysisPlanStatus.DRAFT,
    )


class ManualAnalysisPlanRule(Protocol):
    """A rule a manual analysis plan must pass. Check returns its problems, or none."""

    def check(self, item: ManualAnalysisPlan) -> list[str]: ...


@dataclass
class ManualAnalysisPlanCodePrefixRule:
    prefix: str

    def check(self, item: ManualAnalysisPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualAnalysisPlanOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisPlan) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisPlanNameLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisPlanValidator:
    """Runs every rule of a manual analysis plan."""

    rules: list[ManualAnalysisPlanRule]

    def validate(self, item: ManualAnalysisPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAnalysisPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAnalysisPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_analysis_plan_validator() -> ManualAnalysisPlanValidator:
    return ManualAnalysisPlanValidator(
        rules=[ManualAnalysisPlanCodePrefixRule(prefix="REF"), ManualAnalysisPlanOwnerTeamLengthRule(max_length=80), ManualAnalysisPlanNameLengthRule(max_length=32)],
    )


class ManualAnalysisPlanStore(Protocol):
    """Keeps manual analysis plans by code."""

    def find(self, code: str) -> ManualAnalysisPlan | None: ...

    def save(self, item: ManualAnalysisPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAnalysisPlan]: ...


@dataclass
class MemoryManualAnalysisPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAnalysisPlan]
    order: list[str]

    def find(self, code: str) -> ManualAnalysisPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAnalysisPlan) -> None:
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

    def list(self) -> list[ManualAnalysisPlan]:
        out: list[ManualAnalysisPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_analysis_plan_store() -> ManualAnalysisPlanStore:
    return MemoryManualAnalysisPlanStore(items={}, order=[])


@dataclass
class CachedManualAnalysisPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAnalysisPlanStore
    entries: dict[str, ManualAnalysisPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAnalysisPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAnalysisPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAnalysisPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAnalysisPlan]:
        return self.inner.list()


def new_cached_manual_analysis_plan_store(
    inner: MemoryManualAnalysisPlanStore,
    ttl: int,
    clock: Clock,
) -> ManualAnalysisPlanStore:
    return CachedManualAnalysisPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAnalysisPlanQuery:
    """Selects manual analysis plans. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAnalysisPlan) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAnalysisPlan]) -> list[ManualAnalysisPlan]:
        matched: list[ManualAnalysisPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_analysis_plans(
    store: ManualAnalysisPlanStore,
    query: ManualAnalysisPlanQuery,
) -> list[ManualAnalysisPlan]:
    return query.apply(store.list())


class ManualAnalysisPlanFactor(Protocol):
    """One step of the manual analysis plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAnalysisPlan, value: float) -> float: ...


@dataclass
class MinimumManualAnalysisPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualAnalysisPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualAnalysisPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualAnalysisPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualAnalysisPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAnalysisPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamManualAnalysisPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ManualAnalysisPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualAnalysisPlanEngine:
    """Runs the manual analysis plan steps in order and keeps a trace of each."""

    steps: list[ManualAnalysisPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualAnalysisPlan) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ManualAnalysisPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_analysis_plan_engine() -> ManualAnalysisPlanEngine:
    return ManualAnalysisPlanEngine(
        steps=[MinimumManualAnalysisPlanAdjuster(minimum=41.6), TieredManualAnalysisPlanAdjuster(bounds=[167.0, 7544.0, 9537.0, 9718.0], rates=[0.97, 1.16, 1.15, 1.15]), RoundingManualAnalysisPlanAdjuster(step=0.1), OwnerTeamManualAnalysisPlanAdjuster(factors={"retail": 0.89})],
        trace=[],
        floor=4.2,
        ceiling=2053.1,
    )


@dataclass
class ManualAnalysisPlanView:
    """How screens and exports show a manual analysis plan."""

    code: str
    name: str
    amount: str
    weight_text: str
    capacity: str
    visible: str
    owner_team: str
    column_text: str
    status_label: str


def to_manual_analysis_plan_view(item: ManualAnalysisPlan) -> ManualAnalysisPlanView:
    return ManualAnalysisPlanView(
        code=item.code,
        name=item.name,
        amount=format(item.amount, ".2f"),
        weight_text=format(item.weight, ".2f"),
        capacity=str(item.capacity),
        visible=f"{item.visible}",
        owner_team=item.owner_team,
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_manual_analysis_plan_views(items: list[ManualAnalysisPlan]) -> list[ManualAnalysisPlanView]:
    views: list[ManualAnalysisPlanView] = []
    for item in items:
        views.append(to_manual_analysis_plan_view(item))
    return views


def sum_manual_analysis_plan_view(view: ManualAnalysisPlanView) -> float:
    parsed_amount = float(view.amount)
    parsed_weight = float(view.weight_text)
    parsed_capacity = int(view.capacity)
    return parsed_amount + parsed_weight + float(parsed_capacity)


@dataclass
class ManualAnalysisPlanService:
    """Moves manual analysis plans through their life cycle and keeps a journal of what it did."""

    store: ManualAnalysisPlanStore
    validator: ManualAnalysisPlanValidator
    clock: Clock
    journal: list[str]
    engine: ManualAnalysisPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAnalysisPlanStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAnalysisPlanStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis plan {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_analysis_plan_service(store: ManualAnalysisPlanStore, clock: Clock) -> ManualAnalysisPlanService:
    return ManualAnalysisPlanService(
        store=store,
        validator=default_manual_analysis_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_analysis_plan_engine(),
    )


def classify_manual_analysis_plan(score: float) -> str:
    """Names the band a manual analysis plan score falls in."""
    if score < 22.0:
        return "critical"
    if score < 30.3:
        return "elevated"
    if score < 64.6:
        return "low"
    if score < 77.7:
        return "high"
    return "medium"


def manual_analysis_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_analysis_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_manual_analysis_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
