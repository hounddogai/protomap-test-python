"""Capped purpose budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedPurposeBudgetStatus(StrEnum):
    """Where a capped purpose budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedPurposeBudget:
    """A capped purpose budget. Its code is unique within a tenant."""

    code: str
    label: str
    priority: int
    country: str
    margin: float
    status: CappedPurposeBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPurposeBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedPurposeBudgetStatus) -> bool:
        match self.status:
            case CappedPurposeBudgetStatus.DRAFT:
                match next_:
                    case CappedPurposeBudgetStatus.CLOSED:
                        return True
                return False
            case CappedPurposeBudgetStatus.PENDING:
                return next_ == CappedPurposeBudgetStatus.CLOSED
            case CappedPurposeBudgetStatus.ACTIVE:
                match next_:
                    case CappedPurposeBudgetStatus.SUSPENDED:
                        return True
                return False
            case CappedPurposeBudgetStatus.SUSPENDED:
                return next_ == CappedPurposeBudgetStatus.CLOSED
        return False

    def move_to(self, next_: CappedPurposeBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped purpose budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped purpose budget'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.priority) * self.margin, 2)

    def copy(self) -> CappedPurposeBudget:
        return CappedPurposeBudget(
            code=self.code,
            label=self.label,
            priority=self.priority,
            country=self.country,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_purpose_budget(code: str, label: str) -> CappedPurposeBudget:
    """Starts a capped purpose budget in status draft."""
    return CappedPurposeBudget(
        code=code,
        label=label,
        priority=0,
        country="",
        margin=0.0,
        status=CappedPurposeBudgetStatus.DRAFT,
    )


class CappedPurposeBudgetRule(Protocol):
    """A rule a capped purpose budget must pass. Check returns its problems, or none."""

    def check(self, item: CappedPurposeBudget) -> list[str]: ...


@dataclass
class CappedPurposeBudgetRequiredCodeRule:
    message: str

    def check(self, item: CappedPurposeBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPurposeBudgetLabelLengthRule:
    max_length: int

    def check(self, item: CappedPurposeBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPurposeBudgetPriorityRangeRule:
    min: int
    max: int

    def check(self, item: CappedPurposeBudget) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class CappedPurposeBudgetValidator:
    """Runs every rule of a capped purpose budget."""

    rules: list[CappedPurposeBudgetRule]

    def validate(self, item: CappedPurposeBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedPurposeBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPurposeBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_purpose_budget_validator() -> CappedPurposeBudgetValidator:
    return CappedPurposeBudgetValidator(
        rules=[CappedPurposeBudgetRequiredCodeRule(message="capped purpose budget needs a value"), CappedPurposeBudgetLabelLengthRule(max_length=1000), CappedPurposeBudgetPriorityRangeRule(min=80, max=80)],
    )


class CappedPurposeBudgetStore(Protocol):
    """Keeps capped purpose budgets by code."""

    def find(self, code: str) -> CappedPurposeBudget | None: ...

    def save(self, item: CappedPurposeBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPurposeBudget]: ...


@dataclass
class MemoryCappedPurposeBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPurposeBudget]
    order: list[str]

    def find(self, code: str) -> CappedPurposeBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPurposeBudget) -> None:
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

    def list(self) -> list[CappedPurposeBudget]:
        out: list[CappedPurposeBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_purpose_budget_store() -> CappedPurposeBudgetStore:
    return MemoryCappedPurposeBudgetStore(items={}, order=[])


@dataclass
class CachedCappedPurposeBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPurposeBudgetStore
    entries: dict[str, CappedPurposeBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPurposeBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPurposeBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPurposeBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPurposeBudget]:
        return self.inner.list()


def new_cached_capped_purpose_budget_store(
    inner: MemoryCappedPurposeBudgetStore,
    ttl: int,
    clock: Clock,
) -> CappedPurposeBudgetStore:
    return CachedCappedPurposeBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPurposeBudgetQuery:
    """Selects capped purpose budgets. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPurposeBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPurposeBudget]) -> list[CappedPurposeBudget]:
        matched: list[CappedPurposeBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_purpose_budgets(
    store: CappedPurposeBudgetStore,
    query: CappedPurposeBudgetQuery,
) -> list[CappedPurposeBudget]:
    return query.apply(store.list())


class CappedPurposeBudgetStep(Protocol):
    """One step of the capped purpose budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedPurposeBudget, value: float) -> float: ...


@dataclass
class CappedPurposeBudgetPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CappedPurposeBudget, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedCappedPurposeBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedPurposeBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedPurposeBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedPurposeBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedPurposeBudgetEngine:
    """Runs the capped purpose budget steps in order and keeps a trace of each."""

    steps: list[CappedPurposeBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedPurposeBudget) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedPurposeBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_purpose_budget_engine(flags: Registry) -> CappedPurposeBudgetEngine:
    return CappedPurposeBudgetEngine(
        steps=[CappedPurposeBudgetPriorityOffsetAdjuster(weight=1.48), FlaggedCappedPurposeBudgetAdjuster(flags=flags, flag="capped-purpose-budget-default", percent=-3.7), PercentCappedPurposeBudgetAdjuster(percent=-3.2)],
        trace=[],
        floor=4.5,
        ceiling=89837.0,
    )


@dataclass
class CappedPurposeBudgetView:
    """How screens and exports show a capped purpose budget."""

    code: str
    label_text: str
    priority: str
    country: str
    margin: str
    status_label: str


def to_capped_purpose_budget_view(item: CappedPurposeBudget) -> CappedPurposeBudgetView:
    return CappedPurposeBudgetView(
        code=item.code,
        label_text=item.label,
        priority=str(item.priority),
        country=item.country,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_purpose_budget_views(items: list[CappedPurposeBudget]) -> list[CappedPurposeBudgetView]:
    views: list[CappedPurposeBudgetView] = []
    for item in items:
        views.append(to_capped_purpose_budget_view(item))
    return views


def sum_capped_purpose_budget_view(view: CappedPurposeBudgetView) -> float:
    parsed_priority = int(view.priority)
    parsed_margin = float(view.margin)
    return float(parsed_priority) + parsed_margin


@dataclass
class CappedPurposeBudgetReport:
    """Totals of capped purpose budgets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_capped_purpose_budget_report(
    title: str,
    items: list[CappedPurposeBudget],
    clock: Clock,
) -> CappedPurposeBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedPurposeBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedPurposeBudgetManager:
    """Moves capped purpose budgets through their life cycle and keeps a journal of what it did."""

    store: CappedPurposeBudgetStore
    validator: CappedPurposeBudgetValidator
    clock: Clock
    journal: list[str]
    engine: CappedPurposeBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPurposeBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPurposeBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped purpose budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_capped_purpose_budget_manager(
    store: CappedPurposeBudgetStore,
    clock: Clock,
    flags: Registry,
) -> CappedPurposeBudgetManager:
    return CappedPurposeBudgetManager(
        store=store,
        validator=default_capped_purpose_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_purpose_budget_engine(flags),
    )


def probe_capped_purpose_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-purpose-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_purpose_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
