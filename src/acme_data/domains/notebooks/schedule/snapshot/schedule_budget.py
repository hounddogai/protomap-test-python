"""Schedule budgets: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleBudgetStatus(StrEnum):
    """Where a schedule budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleBudget:
    """A schedule budget as the schedule team keeps it."""

    code: str
    name: str
    priority: int
    starts_at: int
    job_id: str
    status: ScheduleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleBudgetStatus) -> bool:
        match self.status:
            case ScheduleBudgetStatus.DRAFT:
                return next_ == ScheduleBudgetStatus.ACTIVE
            case ScheduleBudgetStatus.PENDING:
                return next_ == ScheduleBudgetStatus.ACTIVE
            case ScheduleBudgetStatus.ACTIVE:
                match next_:
                    case ScheduleBudgetStatus.CLOSED:
                        return True
                return False
            case ScheduleBudgetStatus.SUSPENDED:
                return next_ == ScheduleBudgetStatus.CLOSED
        return False

    def move_to(self, next_: ScheduleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(float(self.starts_at) * float(self.priority), 2)

    def copy(self) -> ScheduleBudget:
        return ScheduleBudget(
            code=self.code,
            name=self.name,
            priority=self.priority,
            starts_at=self.starts_at,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schedule_budget(code: str, name: str) -> ScheduleBudget:
    """Starts a schedule budget in status draft."""
    return ScheduleBudget(
        code=code,
        name=name,
        priority=0,
        starts_at=0,
        job_id="",
        status=ScheduleBudgetStatus.DRAFT,
    )


class ScheduleBudgetRule(Protocol):
    """A rule a schedule budget must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleBudget) -> list[str]: ...


@dataclass
class ScheduleBudgetPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleBudget) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleBudgetJobIdLengthRule:
    max_length: int

    def check(self, item: ScheduleBudget) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleBudgetRequiredNameRule:
    message: str

    def check(self, item: ScheduleBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleBudgetCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleBudgetValidator:
    """Runs every rule of a schedule budget."""

    rules: list[ScheduleBudgetRule]

    def validate(self, item: ScheduleBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_budget_validator() -> ScheduleBudgetValidator:
    return ScheduleBudgetValidator(
        rules=[ScheduleBudgetPriorityRangeRule(min=16, max=64), ScheduleBudgetJobIdLengthRule(max_length=120), ScheduleBudgetCodePrefixRule(prefix="ACM"), ScheduleBudgetRequiredNameRule(message="schedule budget needs an entry"), ScheduleBudgetCodeLengthRule(max_length=86400)],
    )


class ScheduleBudgetStore(Protocol):
    """Keeps schedule budgets by code."""

    def find(self, code: str) -> ScheduleBudget | None: ...

    def save(self, item: ScheduleBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleBudget]: ...


@dataclass
class MemoryScheduleBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleBudget]
    order: list[str]

    def find(self, code: str) -> ScheduleBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleBudget) -> None:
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

    def list(self) -> list[ScheduleBudget]:
        out: list[ScheduleBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_budget_store() -> ScheduleBudgetStore:
    return MemoryScheduleBudgetStore(items={}, order=[])


@dataclass
class CachedScheduleBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleBudgetStore
    entries: dict[str, ScheduleBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleBudget]:
        return self.inner.list()


def new_cached_schedule_budget_store(
    inner: MemoryScheduleBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduleBudgetStore:
    return CachedScheduleBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleBudgetQuery:
    """Selects schedule budgets. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleBudget]) -> list[ScheduleBudget]:
        matched: list[ScheduleBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_budgets(store: ScheduleBudgetStore, query: ScheduleBudgetQuery) -> list[ScheduleBudget]:
    return query.apply(store.list())


class ScheduleBudgetFactor(Protocol):
    """One step of the schedule budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleBudget, value: float) -> float: ...


@dataclass
class MinimumScheduleBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduleBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduleBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduleBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduleBudgetStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ScheduleBudget, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class ScheduleBudgetEngine:
    """Runs the schedule budget steps in order and keeps a trace of each."""

    steps: list[ScheduleBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduleBudget) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ScheduleBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schedule_budget_engine(flags: Registry) -> ScheduleBudgetEngine:
    return ScheduleBudgetEngine(
        steps=[MinimumScheduleBudgetAdjuster(minimum=17.0), CapScheduleBudgetAdjuster(cap=31483.0), TieredScheduleBudgetAdjuster(bounds=[1113.0, 5601.0, 8370.0], rates=[1.0, 1.09, 0.9]), FlaggedScheduleBudgetAdjuster(flags=flags, flag="schedule-budget-tiered", percent=3.7), ScheduleBudgetStartsAtOffsetAdjuster(weight=0.67)],
        trace=[],
        floor=2.4,
        ceiling=45413.8,
    )


@dataclass
class ScheduleBudgetReport:
    """Totals of schedule budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_schedule_budget_report(title: str, items: list[ScheduleBudget], clock: Clock) -> ScheduleBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleBudgetDesk:
    """Moves schedule budgets through their life cycle and keeps a journal of what it did."""

    store: ScheduleBudgetStore
    validator: ScheduleBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schedule_budget_desk(store: ScheduleBudgetStore, clock: Clock, flags: Registry) -> ScheduleBudgetDesk:
    return ScheduleBudgetDesk(
        store=store,
        validator=default_schedule_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_budget_engine(flags),
    )


def schedule_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29269.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29269.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_schedule_budget(score: float) -> str:
    """Names the band a schedule budget score falls in."""
    if score < 10.8:
        return "elevated"
    if score < 43.0:
        return "medium"
    if score < 82.3:
        return "critical"
    return "watch"
