"""Query cost schedules: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostScheduleStatus(StrEnum):
    """Where a query cost schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryCostSchedule:
    """A query cost schedule as the query cost team keeps it."""

    code: str
    name: str
    pinned: bool
    null_ratio: float
    margin: float
    phone: str
    bytes_scanned: int
    status: QueryCostScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostScheduleStatus) -> bool:
        match self.status:
            case QueryCostScheduleStatus.CREATED:
                return next_ == QueryCostScheduleStatus.VALIDATED
            case QueryCostScheduleStatus.VALIDATED:
                match next_:
                    case QueryCostScheduleStatus.PUBLISHED:
                        return True
                return False
            case QueryCostScheduleStatus.PUBLISHED:
                return next_ == QueryCostScheduleStatus.RETIRED
        return False

    def move_to(self, next_: QueryCostScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query cost schedule'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.null_ratio - float(self.bytes_scanned), 2)

    def copy(self) -> QueryCostSchedule:
        return QueryCostSchedule(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            null_ratio=self.null_ratio,
            margin=self.margin,
            phone=self.phone,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_cost_schedule(code: str, name: str) -> QueryCostSchedule:
    """Starts a query cost schedule in status created."""
    return QueryCostSchedule(
        code=code,
        name=name,
        pinned=False,
        null_ratio=0.0,
        margin=0.0,
        phone="",
        bytes_scanned=0,
        status=QueryCostScheduleStatus.CREATED,
    )


class QueryCostScheduleRule(Protocol):
    """A rule a query cost schedule must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostSchedule) -> list[str]: ...


@dataclass
class QueryCostSchedulePinnedGuardRule:
    limit: float

    def check(self, item: QueryCostSchedule) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class QueryCostScheduleCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostScheduleRequiredPhoneRule:
    message: str

    def check(self, item: QueryCostSchedule) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostScheduleCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostScheduleValidator:
    """Runs every rule of a query cost schedule."""

    rules: list[QueryCostScheduleRule]

    def validate(self, item: QueryCostSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_schedule_validator() -> QueryCostScheduleValidator:
    return QueryCostScheduleValidator(
        rules=[QueryCostSchedulePinnedGuardRule(limit=2.0), QueryCostScheduleCodeLengthRule(max_length=120), QueryCostScheduleRequiredPhoneRule(message="query cost schedule needs an entry"), QueryCostScheduleCodePrefixRule(prefix="ACM")],
    )


class QueryCostScheduleStore(Protocol):
    """Keeps query cost schedules by code."""

    def find(self, code: str) -> QueryCostSchedule | None: ...

    def save(self, item: QueryCostSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostSchedule]: ...


@dataclass
class MemoryQueryCostScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostSchedule]
    order: list[str]

    def find(self, code: str) -> QueryCostSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostSchedule) -> None:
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

    def list(self) -> list[QueryCostSchedule]:
        out: list[QueryCostSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_schedule_store() -> QueryCostScheduleStore:
    return MemoryQueryCostScheduleStore(items={}, order=[])


@dataclass
class CachedQueryCostScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostScheduleStore
    entries: dict[str, QueryCostSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostSchedule]:
        return self.inner.list()


def new_cached_query_cost_schedule_store(
    inner: MemoryQueryCostScheduleStore,
    ttl: int,
    clock: Clock,
) -> QueryCostScheduleStore:
    return CachedQueryCostScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostScheduleQuery:
    """Selects query cost schedules. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostSchedule]) -> list[QueryCostSchedule]:
        matched: list[QueryCostSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_schedules(
    store: QueryCostScheduleStore,
    query: QueryCostScheduleQuery,
) -> list[QueryCostSchedule]:
    return query.apply(store.list())


class QueryCostScheduleFactor(Protocol):
    """One step of the query cost schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostSchedule, value: float) -> float: ...


@dataclass
class PercentQueryCostScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryCostScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostScheduleNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: QueryCostSchedule, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapQueryCostScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryCostScheduleEngine:
    """Runs the query cost schedule steps in order and keeps a trace of each."""

    steps: list[QueryCostScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryCostSchedule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_cost_schedule_engine() -> QueryCostScheduleEngine:
    return QueryCostScheduleEngine(
        steps=[PercentQueryCostScheduleAdjuster(percent=3.7), MinimumQueryCostScheduleAdjuster(minimum=37.8), QueryCostScheduleNullRatioOffsetAdjuster(weight=1.62), CapQueryCostScheduleAdjuster(cap=4691.0)],
        trace=[],
        floor=3.9,
        ceiling=13984.2,
    )


@dataclass
class QueryCostScheduleReport:
    """Totals of query cost schedules by name."""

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


def build_query_cost_schedule_report(
    title: str,
    items: list[QueryCostSchedule],
    clock: Clock,
) -> QueryCostScheduleReport:
    groups: dict[str, list[QueryCostSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return QueryCostScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryCostScheduleWorkflow:
    """Moves query cost schedules through their life cycle and keeps a journal of what it did."""

    store: QueryCostScheduleStore
    validator: QueryCostScheduleValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost schedule {code} not found")
        result = self.engine.price(item)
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


def new_query_cost_schedule_workflow(store: QueryCostScheduleStore, clock: Clock) -> QueryCostScheduleWorkflow:
    return QueryCostScheduleWorkflow(
        store=store,
        validator=default_query_cost_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_schedule_engine(),
    )


def normalize_query_cost_schedule_code(code: str) -> str:
    """Puts a query cost schedule code in its canonical QCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCS-"):
        return clean
    return f"QCS-{clean.replace(' ', '-')}"


def classify_query_cost_schedule(score: float) -> str:
    """Names the band a query cost schedule score falls in."""
    if score < 5.7:
        return "ok"
    if score < 60.2:
        return "low"
    if score < 81.8:
        return "high"
    return "medium"


def query_cost_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17059.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17059.0:
            break
        spent += amount
        accepted += 1
    return accepted
