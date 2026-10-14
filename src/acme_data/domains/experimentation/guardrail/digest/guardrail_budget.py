"""Guardrail budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailBudgetStatus(StrEnum):
    """Where a guardrail budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailBudget:
    """The record of a guardrail budget and its current status."""

    code: str
    name: str
    capacity: int
    description: str
    notes: str
    owner_id: str
    rate: float
    amount: float
    channel: str
    dataset_id: str
    duration_minutes: int
    status: GuardrailBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailBudgetStatus) -> bool:
        match self.status:
            case GuardrailBudgetStatus.PLANNED:
                match next_:
                    case GuardrailBudgetStatus.SCHEDULED | GuardrailBudgetStatus.COMPLETED:
                        return True
                return False
            case GuardrailBudgetStatus.SCHEDULED:
                return next_ == GuardrailBudgetStatus.IN_PROGRESS or next_ == GuardrailBudgetStatus.CANCELLED
            case GuardrailBudgetStatus.IN_PROGRESS:
                return next_ == GuardrailBudgetStatus.CANCELLED
            case GuardrailBudgetStatus.COMPLETED:
                return next_ == GuardrailBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: GuardrailBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) * self.rate, 2)

    def copy(self) -> GuardrailBudget:
        return GuardrailBudget(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            description=self.description,
            notes=self.notes,
            owner_id=self.owner_id,
            rate=self.rate,
            amount=self.amount,
            channel=self.channel,
            dataset_id=self.dataset_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_guardrail_budget(code: str, name: str) -> GuardrailBudget:
    """Starts a guardrail budget in status planned."""
    return GuardrailBudget(
        code=code,
        name=name,
        capacity=0,
        description="",
        notes="",
        owner_id="",
        rate=0.0,
        amount=0.0,
        channel="",
        dataset_id="",
        duration_minutes=0,
        status=GuardrailBudgetStatus.PLANNED,
    )


class GuardrailBudgetRule(Protocol):
    """A rule a guardrail budget must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailBudget) -> list[str]: ...


@dataclass
class GuardrailBudgetNameLengthRule:
    max_length: int

    def check(self, item: GuardrailBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailBudgetRequiredNameRule:
    message: str

    def check(self, item: GuardrailBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: GuardrailBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailBudgetValidator:
    """Runs every rule of a guardrail budget."""

    rules: list[GuardrailBudgetRule]

    def validate(self, item: GuardrailBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_budget_validator() -> GuardrailBudgetValidator:
    return GuardrailBudgetValidator(
        rules=[GuardrailBudgetNameLengthRule(max_length=32), GuardrailBudgetCapacityRangeRule(min=80, max=1000), GuardrailBudgetRequiredNameRule(message="guardrail budget needs this field"), GuardrailBudgetRequiredDescriptionRule(message="guardrail budget needs this field")],
    )


class GuardrailBudgetStore(Protocol):
    """Keeps guardrail budgets by code."""

    def find(self, code: str) -> GuardrailBudget | None: ...

    def save(self, item: GuardrailBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailBudget]: ...


@dataclass
class MemoryGuardrailBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailBudget]
    order: list[str]

    def find(self, code: str) -> GuardrailBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailBudget) -> None:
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

    def list(self) -> list[GuardrailBudget]:
        out: list[GuardrailBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_budget_store() -> GuardrailBudgetStore:
    return MemoryGuardrailBudgetStore(items={}, order=[])


@dataclass
class CachedGuardrailBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailBudgetStore
    entries: dict[str, GuardrailBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailBudget]:
        return self.inner.list()


def new_cached_guardrail_budget_store(
    inner: MemoryGuardrailBudgetStore,
    ttl: int,
    clock: Clock,
) -> GuardrailBudgetStore:
    return CachedGuardrailBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailBudgetQuery:
    """Selects guardrail budgets. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailBudget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailBudget]) -> list[GuardrailBudget]:
        matched: list[GuardrailBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_budgets(store: GuardrailBudgetStore, query: GuardrailBudgetQuery) -> list[GuardrailBudget]:
    return query.apply(store.list())


class GuardrailBudgetAdjuster(Protocol):
    """One step of the guardrail budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailBudget, value: float) -> float: ...


@dataclass
class CapGuardrailBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGuardrailBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelGuardrailBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GuardrailBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGuardrailBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailBudgetCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: GuardrailBudget, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class PercentGuardrailBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailBudgetEngine:
    """Runs the guardrail budget steps in order and keeps a trace of each."""

    steps: list[GuardrailBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailBudget) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[GuardrailBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_budget_engine(flags: Registry) -> GuardrailBudgetEngine:
    return GuardrailBudgetEngine(
        steps=[CapGuardrailBudgetAdjuster(cap=44191.0), MinimumGuardrailBudgetAdjuster(minimum=32.6), ChannelGuardrailBudgetAdjuster(factors={"retail": 0.9, "north": 0.91}), FlaggedGuardrailBudgetAdjuster(flags=flags, flag="guardrail-budget-scheduled", percent=7.7), GuardrailBudgetCapacityOffsetAdjuster(weight=1.94), PercentGuardrailBudgetAdjuster(percent=-11.3)],
        trace=[],
        floor=0.8,
        ceiling=43266.6,
    )


@dataclass
class GuardrailBudgetView:
    """How screens and exports show a guardrail budget."""

    code: str
    name_text: str
    capacity_text: str
    description: str
    notes: str
    owner_id: str
    rate: str
    amount: str
    channel: str
    dataset_id_text: str
    duration_minutes: str
    status_label: str


def to_guardrail_budget_view(item: GuardrailBudget) -> GuardrailBudgetView:
    return GuardrailBudgetView(
        code=item.code,
        name_text=item.name,
        capacity_text=str(item.capacity),
        description=truncate(item.description, 64),
        notes=truncate(item.notes, 80),
        owner_id=item.owner_id,
        rate=format(item.rate, ".2f"),
        amount=format(item.amount, ".2f"),
        channel=item.channel,
        dataset_id_text=truncate(item.dataset_id, 120),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_budget_views(items: list[GuardrailBudget]) -> list[GuardrailBudgetView]:
    views: list[GuardrailBudgetView] = []
    for item in items:
        views.append(to_guardrail_budget_view(item))
    return views


def sum_guardrail_budget_view(view: GuardrailBudgetView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_rate = float(view.rate)
    parsed_amount = float(view.amount)
    return float(parsed_capacity) + parsed_rate + parsed_amount


@dataclass
class GuardrailBudgetReport:
    """Totals of guardrail budgets by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_guardrail_budget_report(title: str, items: list[GuardrailBudget], clock: Clock) -> GuardrailBudgetReport:
    groups: dict[str, list[GuardrailBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return GuardrailBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailBudgetCoordinator:
    """Moves guardrail budgets through their life cycle and keeps a journal of what it did."""

    store: GuardrailBudgetStore
    validator: GuardrailBudgetValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail budget {code} not found")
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


def new_guardrail_budget_coordinator(
    store: GuardrailBudgetStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailBudgetCoordinator:
    return GuardrailBudgetCoordinator(
        store=store,
        validator=default_guardrail_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_budget_engine(flags),
    )


def guardrail_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21911.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21911.0:
            break
        spent += amount
        accepted += 1
    return accepted


def guardrail_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_guardrail_budget_code(code: str) -> str:
    """Puts a guardrail budget code in its canonical GB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GB-"):
        return clean
    return f"GB-{clean.replace(' ', '-')}"


def probe_guardrail_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
