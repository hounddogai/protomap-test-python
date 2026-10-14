"""Capped query plan budgets: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedQueryPlanBudgetStatus(StrEnum):
    """Where a capped query plan budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedQueryPlanBudget:
    """One capped query plan budget, with what the planners need to act on it."""

    code: str
    title: str
    name: str
    floor_value: float
    locale: str
    capacity: int
    country: str
    channel: str
    starts_at: int
    duration_minutes: int
    status: CappedQueryPlanBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryPlanBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryPlanBudgetStatus) -> bool:
        match self.status:
            case CappedQueryPlanBudgetStatus.DRAFT:
                return next_ == CappedQueryPlanBudgetStatus.SUSPENDED or next_ == CappedQueryPlanBudgetStatus.CLOSED
            case CappedQueryPlanBudgetStatus.PENDING:
                match next_:
                    case CappedQueryPlanBudgetStatus.SUSPENDED:
                        return True
                return False
            case CappedQueryPlanBudgetStatus.ACTIVE:
                match next_:
                    case CappedQueryPlanBudgetStatus.SUSPENDED | CappedQueryPlanBudgetStatus.CLOSED:
                        return True
                return False
            case CappedQueryPlanBudgetStatus.SUSPENDED:
                return next_ == CappedQueryPlanBudgetStatus.CLOSED
        return False

    def move_to(self, next_: CappedQueryPlanBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query plan budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(float(self.capacity) + float(self.duration_minutes), 2)

    def copy(self) -> CappedQueryPlanBudget:
        return CappedQueryPlanBudget(
            code=self.code,
            title=self.title,
            name=self.name,
            floor_value=self.floor_value,
            locale=self.locale,
            capacity=self.capacity,
            country=self.country,
            channel=self.channel,
            starts_at=self.starts_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_query_plan_budget(code: str, title: str) -> CappedQueryPlanBudget:
    """Starts a capped query plan budget in status draft."""
    return CappedQueryPlanBudget(
        code=code,
        title=title,
        name="",
        floor_value=0.0,
        locale="",
        capacity=0,
        country="",
        channel="",
        starts_at=0,
        duration_minutes=0,
        status=CappedQueryPlanBudgetStatus.DRAFT,
    )


class CappedQueryPlanBudgetRule(Protocol):
    """A rule a capped query plan budget must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryPlanBudget) -> list[str]: ...


@dataclass
class CappedQueryPlanBudgetTitleLengthRule:
    max_length: int

    def check(self, item: CappedQueryPlanBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryPlanBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: CappedQueryPlanBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class CappedQueryPlanBudgetRequiredCodeRule:
    message: str

    def check(self, item: CappedQueryPlanBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryPlanBudgetCodePrefixRule:
    prefix: str

    def check(self, item: CappedQueryPlanBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedQueryPlanBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedQueryPlanBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryPlanBudgetValidator:
    """Runs every rule of a capped query plan budget."""

    rules: list[CappedQueryPlanBudgetRule]

    def validate(self, item: CappedQueryPlanBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedQueryPlanBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryPlanBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_plan_budget_validator() -> CappedQueryPlanBudgetValidator:
    return CappedQueryPlanBudgetValidator(
        rules=[CappedQueryPlanBudgetTitleLengthRule(max_length=255), CappedQueryPlanBudgetAllowedNameRule(allowed=[]), CappedQueryPlanBudgetRequiredCodeRule(message="capped query plan budget needs a value"), CappedQueryPlanBudgetCodePrefixRule(prefix="REF"), CappedQueryPlanBudgetCapacityRangeRule(min=255, max=1000)],
    )


class CappedQueryPlanBudgetStore(Protocol):
    """Keeps capped query plan budgets by code."""

    def find(self, code: str) -> CappedQueryPlanBudget | None: ...

    def save(self, item: CappedQueryPlanBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQueryPlanBudget]: ...


@dataclass
class MemoryCappedQueryPlanBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQueryPlanBudget]
    order: list[str]

    def find(self, code: str) -> CappedQueryPlanBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQueryPlanBudget) -> None:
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

    def list(self) -> list[CappedQueryPlanBudget]:
        out: list[CappedQueryPlanBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_query_plan_budget_store() -> CappedQueryPlanBudgetStore:
    return MemoryCappedQueryPlanBudgetStore(items={}, order=[])


@dataclass
class CachedCappedQueryPlanBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQueryPlanBudgetStore
    entries: dict[str, CappedQueryPlanBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQueryPlanBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQueryPlanBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQueryPlanBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQueryPlanBudget]:
        return self.inner.list()


def new_cached_capped_query_plan_budget_store(
    inner: MemoryCappedQueryPlanBudgetStore,
    ttl: int,
    clock: Clock,
) -> CappedQueryPlanBudgetStore:
    return CachedCappedQueryPlanBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQueryPlanBudgetQuery:
    """Selects capped query plan budgets. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQueryPlanBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQueryPlanBudget]) -> list[CappedQueryPlanBudget]:
        matched: list[CappedQueryPlanBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_query_plan_budgets(
    store: CappedQueryPlanBudgetStore,
    query: CappedQueryPlanBudgetQuery,
) -> list[CappedQueryPlanBudget]:
    return query.apply(store.list())


class CappedQueryPlanBudgetFactor(Protocol):
    """One step of the capped query plan budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQueryPlanBudget, value: float) -> float: ...


@dataclass
class CappedQueryPlanBudgetFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: CappedQueryPlanBudget, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RoundingCappedQueryPlanBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQueryPlanBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleCappedQueryPlanBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedQueryPlanBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedQueryPlanBudgetEngine:
    """Runs the capped query plan budget steps in order and keeps a trace of each."""

    steps: list[CappedQueryPlanBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedQueryPlanBudget) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[CappedQueryPlanBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_query_plan_budget_engine() -> CappedQueryPlanBudgetEngine:
    return CappedQueryPlanBudgetEngine(
        steps=[CappedQueryPlanBudgetFloorValueOffsetAdjuster(weight=1.25), RoundingCappedQueryPlanBudgetAdjuster(step=5.0), LocaleCappedQueryPlanBudgetAdjuster(factors={"south": 1.18, "online": 0.76})],
        trace=[],
        floor=2.3,
        ceiling=68131.5,
    )


@dataclass
class CappedQueryPlanBudgetReport:
    """Totals of capped query plan budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_capped_query_plan_budget_report(
    title: str,
    items: list[CappedQueryPlanBudget],
    clock: Clock,
) -> CappedQueryPlanBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedQueryPlanBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_query_plan_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_query_plan_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_capped_query_plan_budget_code(code: str) -> str:
    """Puts a capped query plan budget code in its canonical CQPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQPB-"):
        return clean
    return f"CQPB-{clean.replace(' ', '-')}"
