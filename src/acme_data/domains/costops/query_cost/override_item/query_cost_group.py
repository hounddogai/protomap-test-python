"""Query cost groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryCostGroupStatus(StrEnum):
    """Where a query cost group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryCostGroup:
    """A query cost group. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    job_id: str
    score: float
    cost: float
    threshold: float
    row_count: int
    status: QueryCostGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryCostGroupStatus) -> bool:
        match self.status:
            case QueryCostGroupStatus.NEW:
                return next_ == QueryCostGroupStatus.QUEUED or next_ == QueryCostGroupStatus.DONE
            case QueryCostGroupStatus.QUEUED:
                return next_ == QueryCostGroupStatus.FAILED
            case QueryCostGroupStatus.RUNNING:
                match next_:
                    case QueryCostGroupStatus.DONE | QueryCostGroupStatus.FAILED:
                        return True
                return False
            case QueryCostGroupStatus.DONE:
                return next_ == QueryCostGroupStatus.FAILED
        return False

    def move_to(self, next_: QueryCostGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query cost group'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.sequence) - float(self.row_count), 2)

    def copy(self) -> QueryCostGroup:
        return QueryCostGroup(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            job_id=self.job_id,
            score=self.score,
            cost=self.cost,
            threshold=self.threshold,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_group(code: str, title: str) -> QueryCostGroup:
    """Starts a query cost group in status new."""
    return QueryCostGroup(
        code=code,
        title=title,
        sequence=0,
        job_id="",
        score=0.0,
        cost=0.0,
        threshold=0.0,
        row_count=0,
        status=QueryCostGroupStatus.NEW,
    )


class QueryCostGroupRule(Protocol):
    """A rule a query cost group must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostGroup) -> list[str]: ...


@dataclass
class QueryCostGroupRequiredTitleRule:
    message: str

    def check(self, item: QueryCostGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostGroupCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostGroupCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostGroupTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostGroupValidator:
    """Runs every rule of a query cost group."""

    rules: list[QueryCostGroupRule]

    def validate(self, item: QueryCostGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_group_validator() -> QueryCostGroupValidator:
    return QueryCostGroupValidator(
        rules=[QueryCostGroupRequiredTitleRule(message="query cost group needs an entry"), QueryCostGroupCodePrefixRule(prefix="REF"), QueryCostGroupCodeLengthRule(max_length=120), QueryCostGroupTitleLengthRule(max_length=120)],
    )


class QueryCostGroupStore(Protocol):
    """Keeps query cost groups by code."""

    def find(self, code: str) -> QueryCostGroup | None: ...

    def save(self, item: QueryCostGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostGroup]: ...


@dataclass
class MemoryQueryCostGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostGroup]
    order: list[str]

    def find(self, code: str) -> QueryCostGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostGroup) -> None:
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

    def list(self) -> list[QueryCostGroup]:
        out: list[QueryCostGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_group_store() -> QueryCostGroupStore:
    return MemoryQueryCostGroupStore(items={}, order=[])


@dataclass
class CachedQueryCostGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostGroupStore
    entries: dict[str, QueryCostGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostGroup]:
        return self.inner.list()


def new_cached_query_cost_group_store(
    inner: MemoryQueryCostGroupStore,
    ttl: int,
    clock: Clock,
) -> QueryCostGroupStore:
    return CachedQueryCostGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostGroupQuery:
    """Selects query cost groups. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostGroup]) -> list[QueryCostGroup]:
        matched: list[QueryCostGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_groups(store: QueryCostGroupStore, query: QueryCostGroupQuery) -> list[QueryCostGroup]:
    return query.apply(store.list())


class QueryCostGroupAdjuster(Protocol):
    """One step of the query cost group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostGroup, value: float) -> float: ...


@dataclass
class CapQueryCostGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryCostGroupSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: QueryCostGroup, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class MinimumQueryCostGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQueryCostGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryCostGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQueryCostGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostGroupEngine:
    """Runs the query cost group steps in order and keeps a trace of each."""

    steps: list[QueryCostGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostGroup) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_group_engine(flags: Registry) -> QueryCostGroupEngine:
    return QueryCostGroupEngine(
        steps=[CapQueryCostGroupAdjuster(cap=822.0), QueryCostGroupSequenceOffsetAdjuster(weight=1.57), MinimumQueryCostGroupAdjuster(minimum=25.2), PercentQueryCostGroupAdjuster(percent=2.7), RoundingQueryCostGroupAdjuster(step=0.05), FlaggedQueryCostGroupAdjuster(flags=flags, flag="query-cost-group-capped", percent=-2.0)],
        trace=[],
        floor=1.2,
        ceiling=37366.6,
    )


@dataclass
class QueryCostGroupView:
    """How screens and exports show a query cost group."""

    code: str
    title: str
    sequence: str
    job_id_text: str
    score: str
    cost: str
    threshold_text: str
    row_count: str
    status_label: str


def to_query_cost_group_view(item: QueryCostGroup) -> QueryCostGroupView:
    return QueryCostGroupView(
        code=item.code,
        title=item.title,
        sequence=str(item.sequence),
        job_id_text=item.job_id,
        score=format(item.score, ".2f"),
        cost=format(item.cost, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_group_views(items: list[QueryCostGroup]) -> list[QueryCostGroupView]:
    views: list[QueryCostGroupView] = []
    for item in items:
        views.append(to_query_cost_group_view(item))
    return views


def sum_query_cost_group_view(view: QueryCostGroupView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_score = float(view.score)
    parsed_cost = float(view.cost)
    return float(parsed_sequence) + parsed_score + parsed_cost


@dataclass
class QueryCostGroupDesk:
    """Moves query cost groups through their life cycle and keeps a journal of what it did."""

    store: QueryCostGroupStore
    validator: QueryCostGroupValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost group {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost group {code} not found")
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


def new_query_cost_group_desk(store: QueryCostGroupStore, clock: Clock, flags: Registry) -> QueryCostGroupDesk:
    return QueryCostGroupDesk(
        store=store,
        validator=default_query_cost_group_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_group_engine(flags),
    )


def query_cost_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def query_cost_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_query_cost_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
