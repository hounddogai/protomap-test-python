"""Query plan checkpoints: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanCheckpointStatus(StrEnum):
    """Where a query plan checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanCheckpoint:
    """A query plan checkpoint as the query plan team keeps it."""

    code: str
    title: str
    watermark: int
    job_id: str
    starts_at: int
    ratio: float
    owner_team: str
    margin: float
    minimum: float
    status: QueryPlanCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanCheckpointStatus) -> bool:
        match self.status:
            case QueryPlanCheckpointStatus.NEW:
                match next_:
                    case QueryPlanCheckpointStatus.QUEUED | QueryPlanCheckpointStatus.FAILED:
                        return True
                return False
            case QueryPlanCheckpointStatus.QUEUED:
                match next_:
                    case QueryPlanCheckpointStatus.RUNNING | QueryPlanCheckpointStatus.DONE:
                        return True
                return False
            case QueryPlanCheckpointStatus.RUNNING:
                match next_:
                    case QueryPlanCheckpointStatus.DONE:
                        return True
                return False
            case QueryPlanCheckpointStatus.DONE:
                match next_:
                    case QueryPlanCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'query plan checkpoint'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.ratio * float(self.starts_at), 2)

    def copy(self) -> QueryPlanCheckpoint:
        return QueryPlanCheckpoint(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            job_id=self.job_id,
            starts_at=self.starts_at,
            ratio=self.ratio,
            owner_team=self.owner_team,
            margin=self.margin,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_plan_checkpoint(code: str, title: str) -> QueryPlanCheckpoint:
    """Starts a query plan checkpoint in status new."""
    return QueryPlanCheckpoint(
        code=code,
        title=title,
        watermark=0,
        job_id="",
        starts_at=0,
        ratio=0.0,
        owner_team="",
        margin=0.0,
        minimum=0.0,
        status=QueryPlanCheckpointStatus.NEW,
    )


class QueryPlanCheckpointRule(Protocol):
    """A rule a query plan checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanCheckpoint) -> list[str]: ...


@dataclass
class QueryPlanCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanCheckpointRequiredJobIdRule:
    message: str

    def check(self, item: QueryPlanCheckpoint) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryPlanCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class QueryPlanCheckpointWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanCheckpoint) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanCheckpointJobIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanCheckpoint) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanCheckpointValidator:
    """Runs every rule of a query plan checkpoint."""

    rules: list[QueryPlanCheckpointRule]

    def validate(self, item: QueryPlanCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_checkpoint_validator() -> QueryPlanCheckpointValidator:
    return QueryPlanCheckpointValidator(
        rules=[QueryPlanCheckpointCodeLengthRule(max_length=32), QueryPlanCheckpointCodePrefixRule(prefix="X"), QueryPlanCheckpointRequiredJobIdRule(message="query plan checkpoint needs an entry"), QueryPlanCheckpointAllowedCodeRule(allowed=["strict", "seasonal", "capped"]), QueryPlanCheckpointWatermarkRangeRule(min=80, max=3600), QueryPlanCheckpointJobIdLengthRule(max_length=80)],
    )


class QueryPlanCheckpointStore(Protocol):
    """Keeps query plan checkpoints by code."""

    def find(self, code: str) -> QueryPlanCheckpoint | None: ...

    def save(self, item: QueryPlanCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanCheckpoint]: ...


@dataclass
class MemoryQueryPlanCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanCheckpoint]
    order: list[str]

    def find(self, code: str) -> QueryPlanCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanCheckpoint) -> None:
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

    def list(self) -> list[QueryPlanCheckpoint]:
        out: list[QueryPlanCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_checkpoint_store() -> QueryPlanCheckpointStore:
    return MemoryQueryPlanCheckpointStore(items={}, order=[])


@dataclass
class CachedQueryPlanCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanCheckpointStore
    entries: dict[str, QueryPlanCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanCheckpoint]:
        return self.inner.list()


def new_cached_query_plan_checkpoint_store(
    inner: MemoryQueryPlanCheckpointStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanCheckpointStore:
    return CachedQueryPlanCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryPlanCheckpointQuery:
    """Selects query plan checkpoints. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanCheckpoint]) -> list[QueryPlanCheckpoint]:
        matched: list[QueryPlanCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_checkpoints(
    store: QueryPlanCheckpointStore,
    query: QueryPlanCheckpointQuery,
) -> list[QueryPlanCheckpoint]:
    return query.apply(store.list())


class QueryPlanCheckpointStep(Protocol):
    """One step of the query plan checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanCheckpoint, value: float) -> float: ...


@dataclass
class OwnerTeamQueryPlanCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: QueryPlanCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanCheckpointMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: QueryPlanCheckpoint, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class PercentQueryPlanCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQueryPlanCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQueryPlanCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanCheckpointEngine:
    """Runs the query plan checkpoint steps in order and keeps a trace of each."""

    steps: list[QueryPlanCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanCheckpoint) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_checkpoint_engine(flags: Registry) -> QueryPlanCheckpointEngine:
    return QueryPlanCheckpointEngine(
        steps=[OwnerTeamQueryPlanCheckpointAdjuster(factors={"west": 1.09, "north": 1.18, "online": 1.22}), QueryPlanCheckpointMinimumOffsetAdjuster(weight=0.93), PercentQueryPlanCheckpointAdjuster(percent=-16.4), FlaggedQueryPlanCheckpointAdjuster(flags=flags, flag="query-plan-checkpoint-strict", percent=9.7), CapQueryPlanCheckpointAdjuster(cap=33380.0)],
        trace=[],
        floor=1.5,
        ceiling=37445.6,
    )


@dataclass
class QueryPlanCheckpointReport:
    """Totals of query plan checkpoints by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_query_plan_checkpoint_report(
    title: str,
    items: list[QueryPlanCheckpoint],
    clock: Clock,
) -> QueryPlanCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanCheckpointCoordinator:
    """Moves query plan checkpoints through their life cycle and keeps a journal of what it did."""

    store: QueryPlanCheckpointStore
    validator: QueryPlanCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_query_plan_checkpoint_coordinator(
    store: QueryPlanCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> QueryPlanCheckpointCoordinator:
    return QueryPlanCheckpointCoordinator(
        store=store,
        validator=default_query_plan_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_checkpoint_engine(flags),
    )


def query_plan_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14552.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14552.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_query_plan_checkpoint(score: float) -> str:
    """Names the band a query plan checkpoint score falls in."""
    if score < 2.5:
        return "elevated"
    if score < 39.6:
        return "ok"
    if score < 66.9:
        return "watch"
    if score < 73.9:
        return "low"
    return "minimal"


def normalize_query_plan_checkpoint_code(code: str) -> str:
    """Puts a query plan checkpoint code in its canonical QPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPC-"):
        return clean
    return f"QPC-{clean.replace(' ', '-')}"


def query_plan_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
