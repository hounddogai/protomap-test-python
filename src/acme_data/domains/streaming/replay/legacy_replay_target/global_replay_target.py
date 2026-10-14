"""Global replay targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalReplayTargetStatus(StrEnum):
    """Where a global replay target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalReplayTarget:
    """One global replay target, with what the planners need to act on it."""

    code: str
    name: str
    contact_email: str
    capacity: int
    category: str
    status: GlobalReplayTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalReplayTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalReplayTargetStatus) -> bool:
        match self.status:
            case GlobalReplayTargetStatus.IDLE:
                return next_ == GlobalReplayTargetStatus.WARMING
            case GlobalReplayTargetStatus.WARMING:
                return next_ == GlobalReplayTargetStatus.DRAINING or next_ == GlobalReplayTargetStatus.STOPPED
            case GlobalReplayTargetStatus.READY:
                match next_:
                    case GlobalReplayTargetStatus.DRAINING | GlobalReplayTargetStatus.STOPPED:
                        return True
                return False
            case GlobalReplayTargetStatus.DRAINING:
                match next_:
                    case GlobalReplayTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalReplayTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global replay target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> GlobalReplayTarget:
        return GlobalReplayTarget(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            capacity=self.capacity,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_replay_target(code: str, name: str) -> GlobalReplayTarget:
    """Starts a global replay target in status idle."""
    return GlobalReplayTarget(
        code=code,
        name=name,
        contact_email="",
        capacity=0,
        category="",
        status=GlobalReplayTargetStatus.IDLE,
    )


class GlobalReplayTargetRule(Protocol):
    """A rule a global replay target must pass. Check returns its problems, or none."""

    def check(self, item: GlobalReplayTarget) -> list[str]: ...


@dataclass
class GlobalReplayTargetNameLengthRule:
    max_length: int

    def check(self, item: GlobalReplayTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalReplayTargetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalReplayTarget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalReplayTargetRequiredCategoryRule:
    message: str

    def check(self, item: GlobalReplayTarget) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalReplayTargetValidator:
    """Runs every rule of a global replay target."""

    rules: list[GlobalReplayTargetRule]

    def validate(self, item: GlobalReplayTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalReplayTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalReplayTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_replay_target_validator() -> GlobalReplayTargetValidator:
    return GlobalReplayTargetValidator(
        rules=[GlobalReplayTargetNameLengthRule(max_length=1000), GlobalReplayTargetCapacityRangeRule(min=32, max=1000), GlobalReplayTargetRequiredCategoryRule(message="global replay target needs a value")],
    )


class GlobalReplayTargetStore(Protocol):
    """Keeps global replay targets by code."""

    def find(self, code: str) -> GlobalReplayTarget | None: ...

    def save(self, item: GlobalReplayTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalReplayTarget]: ...


@dataclass
class MemoryGlobalReplayTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalReplayTarget]
    order: list[str]

    def find(self, code: str) -> GlobalReplayTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalReplayTarget) -> None:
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

    def list(self) -> list[GlobalReplayTarget]:
        out: list[GlobalReplayTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_replay_target_store() -> GlobalReplayTargetStore:
    return MemoryGlobalReplayTargetStore(items={}, order=[])


@dataclass
class CachedGlobalReplayTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalReplayTargetStore
    entries: dict[str, GlobalReplayTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalReplayTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalReplayTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalReplayTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalReplayTarget]:
        return self.inner.list()


def new_cached_global_replay_target_store(
    inner: MemoryGlobalReplayTargetStore,
    ttl: int,
    clock: Clock,
) -> GlobalReplayTargetStore:
    return CachedGlobalReplayTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalReplayTargetQuery:
    """Selects global replay targets. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalReplayTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalReplayTarget]) -> list[GlobalReplayTarget]:
        matched: list[GlobalReplayTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_replay_targets(
    store: GlobalReplayTargetStore,
    query: GlobalReplayTargetQuery,
) -> list[GlobalReplayTarget]:
    return query.apply(store.list())


class GlobalReplayTargetModifier(Protocol):
    """One step of the global replay target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalReplayTarget, value: float) -> float: ...


@dataclass
class TieredGlobalReplayTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalReplayTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalReplayTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalReplayTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalReplayTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalReplayTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalReplayTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalReplayTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalReplayTargetCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: GlobalReplayTarget, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class GlobalReplayTargetEngine:
    """Runs the global replay target steps in order and keeps a trace of each."""

    steps: list[GlobalReplayTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalReplayTarget) -> float:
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

    def evaluate_all(self, items: list[GlobalReplayTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_replay_target_engine() -> GlobalReplayTargetEngine:
    return GlobalReplayTargetEngine(
        steps=[TieredGlobalReplayTargetAdjuster(bounds=[4019.0, 6518.0, 9750.0], rates=[0.81, 1.04, 1.05]), RoundingGlobalReplayTargetAdjuster(step=1.0), CapGlobalReplayTargetAdjuster(cap=47706.0), PercentGlobalReplayTargetAdjuster(percent=-20.0), GlobalReplayTargetCapacityOffsetAdjuster(weight=1.55)],
        trace=[],
        floor=0.2,
        ceiling=55729.6,
    )


@dataclass
class GlobalReplayTargetView:
    """How screens and exports show a global replay target."""

    code: str
    name: str
    contact_email: str
    capacity: str
    category_text: str
    status_label: str


def to_global_replay_target_view(item: GlobalReplayTarget) -> GlobalReplayTargetView:
    return GlobalReplayTargetView(
        code=item.code,
        name=item.name,
        contact_email=item.contact_email,
        capacity=str(item.capacity),
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_global_replay_target_views(items: list[GlobalReplayTarget]) -> list[GlobalReplayTargetView]:
    views: list[GlobalReplayTargetView] = []
    for item in items:
        views.append(to_global_replay_target_view(item))
    return views


def sum_global_replay_target_view(view: GlobalReplayTargetView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class GlobalReplayTargetReport:
    """Totals of global replay targets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_global_replay_target_report(
    title: str,
    items: list[GlobalReplayTarget],
    clock: Clock,
) -> GlobalReplayTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalReplayTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalReplayTargetWorkflow:
    """Moves global replay targets through their life cycle and keeps a journal of what it did."""

    store: GlobalReplayTargetStore
    validator: GlobalReplayTargetValidator
    clock: Clock
    journal: list[str]
    engine: GlobalReplayTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global replay target {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalReplayTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global replay target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalReplayTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global replay target {code} not found")
        result = self.engine.run(item)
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


def new_global_replay_target_workflow(store: GlobalReplayTargetStore, clock: Clock) -> GlobalReplayTargetWorkflow:
    return GlobalReplayTargetWorkflow(
        store=store,
        validator=default_global_replay_target_validator(),
        clock=clock,
        journal=[],
        engine=default_global_replay_target_engine(),
    )


def global_replay_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95353.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95353.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_replay_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_global_replay_target_code(code: str) -> str:
    """Puts a global replay target code in its canonical GRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRT-"):
        return clean
    return f"GRT-{clean.replace(' ', '-')}"
