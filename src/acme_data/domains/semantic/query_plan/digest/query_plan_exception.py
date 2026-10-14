"""Query plan exceptions: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryPlanExceptionStatus(StrEnum):
    """Where a query plan exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanException:
    """The record of a query plan exception and its current status."""

    code: str
    label: str
    name: str
    column: str
    approved: bool
    score: float
    status: QueryPlanExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanExceptionStatus) -> bool:
        match self.status:
            case QueryPlanExceptionStatus.NEW:
                match next_:
                    case QueryPlanExceptionStatus.QUEUED:
                        return True
                return False
            case QueryPlanExceptionStatus.QUEUED:
                match next_:
                    case QueryPlanExceptionStatus.RUNNING | QueryPlanExceptionStatus.FAILED:
                        return True
                return False
            case QueryPlanExceptionStatus.RUNNING:
                return next_ == QueryPlanExceptionStatus.DONE or next_ == QueryPlanExceptionStatus.FAILED
            case QueryPlanExceptionStatus.DONE:
                return next_ == QueryPlanExceptionStatus.FAILED
        return False

    def move_to(self, next_: QueryPlanExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> QueryPlanException:
        return QueryPlanException(
            code=self.code,
            label=self.label,
            name=self.name,
            column=self.column,
            approved=self.approved,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_exception(code: str, label: str) -> QueryPlanException:
    """Starts a query plan exception in status new."""
    return QueryPlanException(
        code=code,
        label=label,
        name="",
        column="",
        approved=False,
        score=0.0,
        status=QueryPlanExceptionStatus.NEW,
    )


class QueryPlanExceptionRule(Protocol):
    """A rule a query plan exception must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanException) -> list[str]: ...


@dataclass
class QueryPlanExceptionRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanExceptionCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryPlanException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class QueryPlanExceptionNameLengthRule:
    max_length: int

    def check(self, item: QueryPlanException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanExceptionApprovedGuardRule:
    limit: float

    def check(self, item: QueryPlanException) -> list[str]:
        if item.approved and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while approved"]
        return []


@dataclass
class QueryPlanExceptionValidator:
    """Runs every rule of a query plan exception."""

    rules: list[QueryPlanExceptionRule]

    def validate(self, item: QueryPlanException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_exception_validator() -> QueryPlanExceptionValidator:
    return QueryPlanExceptionValidator(
        rules=[QueryPlanExceptionRequiredCodeRule(message="query plan exception needs an entry"), QueryPlanExceptionCodeLengthRule(max_length=32), QueryPlanExceptionAllowedCodeRule(allowed=["tiered"]), QueryPlanExceptionNameLengthRule(max_length=1000), QueryPlanExceptionApprovedGuardRule(limit=5.2)],
    )


class QueryPlanExceptionStore(Protocol):
    """Keeps query plan exceptions by code."""

    def find(self, code: str) -> QueryPlanException | None: ...

    def save(self, item: QueryPlanException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanException]: ...


@dataclass
class MemoryQueryPlanExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanException]
    order: list[str]

    def find(self, code: str) -> QueryPlanException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanException) -> None:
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

    def list(self) -> list[QueryPlanException]:
        out: list[QueryPlanException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_exception_store() -> QueryPlanExceptionStore:
    return MemoryQueryPlanExceptionStore(items={}, order=[])


@dataclass
class CachedQueryPlanExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanExceptionStore
    entries: dict[str, QueryPlanException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanException]:
        return self.inner.list()


def new_cached_query_plan_exception_store(
    inner: MemoryQueryPlanExceptionStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanExceptionStore:
    return CachedQueryPlanExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryPlanExceptionQuery:
    """Selects query plan exceptions. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanException]) -> list[QueryPlanException]:
        matched: list[QueryPlanException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_exceptions(
    store: QueryPlanExceptionStore,
    query: QueryPlanExceptionQuery,
) -> list[QueryPlanException]:
    return query.apply(store.list())


class QueryPlanExceptionAdjuster(Protocol):
    """One step of the query plan exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanException, value: float) -> float: ...


@dataclass
class CapQueryPlanExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedQueryPlanExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelQueryPlanExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: QueryPlanException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanExceptionScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: QueryPlanException, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentQueryPlanExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanExceptionEngine:
    """Runs the query plan exception steps in order and keeps a trace of each."""

    steps: list[QueryPlanExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanException) -> float:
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

    def evaluate_all(self, items: list[QueryPlanException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_exception_engine(flags: Registry) -> QueryPlanExceptionEngine:
    return QueryPlanExceptionEngine(
        steps=[CapQueryPlanExceptionAdjuster(cap=1742.0), FlaggedQueryPlanExceptionAdjuster(flags=flags, flag="query-plan-exception-manual", percent=8.8), LabelQueryPlanExceptionAdjuster(factors={"online": 1.11, "south": 0.96, "east": 1.18}), QueryPlanExceptionScoreOffsetAdjuster(weight=0.29), PercentQueryPlanExceptionAdjuster(percent=8.3)],
        trace=[],
        floor=0.3,
        ceiling=38458.6,
    )


@dataclass
class QueryPlanExceptionView:
    """How screens and exports show a query plan exception."""

    code: str
    label: str
    name: str
    column: str
    approved: str
    score: str
    status_label: str


def to_query_plan_exception_view(item: QueryPlanException) -> QueryPlanExceptionView:
    return QueryPlanExceptionView(
        code=truncate(item.code, 120),
        label=item.label,
        name=truncate(item.name, 120),
        column=item.column,
        approved=f"{item.approved}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_exception_views(items: list[QueryPlanException]) -> list[QueryPlanExceptionView]:
    views: list[QueryPlanExceptionView] = []
    for item in items:
        views.append(to_query_plan_exception_view(item))
    return views


def sum_query_plan_exception_view(view: QueryPlanExceptionView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def probe_query_plan_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def query_plan_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_plan_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_query_plan_exception_code(code: str) -> str:
    """Puts a query plan exception code in its canonical QPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPE-"):
        return clean
    return f"QPE-{clean.replace(' ', '-')}"
