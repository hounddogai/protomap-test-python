"""Sync run budgets: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunBudgetStatus(StrEnum):
    """Where a sync run budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SyncRunBudget:
    """A sync run budget as the sync run team keeps it."""

    code: str
    name: str
    updated_at: int
    dataset_id: str
    threshold: float
    currency: str
    revision: int
    active: bool
    schema_version: int
    starts_at: int
    status: SyncRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SyncRunBudgetStatus) -> bool:
        match self.status:
            case SyncRunBudgetStatus.NEW:
                return next_ == SyncRunBudgetStatus.DONE or next_ == SyncRunBudgetStatus.FAILED
            case SyncRunBudgetStatus.QUEUED:
                match next_:
                    case SyncRunBudgetStatus.DONE:
                        return True
                return False
            case SyncRunBudgetStatus.RUNNING:
                match next_:
                    case SyncRunBudgetStatus.DONE | SyncRunBudgetStatus.FAILED:
                        return True
                return False
            case SyncRunBudgetStatus.DONE:
                match next_:
                    case SyncRunBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.schema_version) - float(self.starts_at), 2)

    def copy(self) -> SyncRunBudget:
        return SyncRunBudget(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            currency=self.currency,
            revision=self.revision,
            active=self.active,
            schema_version=self.schema_version,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_budget(code: str, name: str) -> SyncRunBudget:
    """Starts a sync run budget in status new."""
    return SyncRunBudget(
        code=code,
        name=name,
        updated_at=0,
        dataset_id="",
        threshold=0.0,
        currency="",
        revision=0,
        active=False,
        schema_version=0,
        starts_at=0,
        status=SyncRunBudgetStatus.NEW,
    )


class SyncRunBudgetRule(Protocol):
    """A rule a sync run budget must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunBudget) -> list[str]: ...


@dataclass
class SyncRunBudgetRequiredNameRule:
    message: str

    def check(self, item: SyncRunBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunBudgetCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunBudgetCurrencyLengthRule:
    max_length: int

    def check(self, item: SyncRunBudget) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: SyncRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunBudgetValidator:
    """Runs every rule of a sync run budget."""

    rules: list[SyncRunBudgetRule]

    def validate(self, item: SyncRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_budget_validator() -> SyncRunBudgetValidator:
    return SyncRunBudgetValidator(
        rules=[SyncRunBudgetRequiredNameRule(message="sync run budget needs a value"), SyncRunBudgetCodePrefixRule(prefix="OPS"), SyncRunBudgetCurrencyLengthRule(max_length=32), SyncRunBudgetRequiredCodeRule(message="sync run budget needs a value")],
    )


class SyncRunBudgetStore(Protocol):
    """Keeps sync run budgets by code."""

    def find(self, code: str) -> SyncRunBudget | None: ...

    def save(self, item: SyncRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunBudget]: ...


@dataclass
class MemorySyncRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunBudget]
    order: list[str]

    def find(self, code: str) -> SyncRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunBudget) -> None:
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

    def list(self) -> list[SyncRunBudget]:
        out: list[SyncRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_budget_store() -> SyncRunBudgetStore:
    return MemorySyncRunBudgetStore(items={}, order=[])


@dataclass
class CachedSyncRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunBudgetStore
    entries: dict[str, SyncRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunBudget]:
        return self.inner.list()


def new_cached_sync_run_budget_store(inner: MemorySyncRunBudgetStore, ttl: int, clock: Clock) -> SyncRunBudgetStore:
    return CachedSyncRunBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunBudgetQuery:
    """Selects sync run budgets. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunBudget]) -> list[SyncRunBudget]:
        matched: list[SyncRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_budgets(store: SyncRunBudgetStore, query: SyncRunBudgetQuery) -> list[SyncRunBudget]:
    return query.apply(store.list())


class SyncRunBudgetStep(Protocol):
    """One step of the sync run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunBudget, value: float) -> float: ...


@dataclass
class CapSyncRunBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameSyncRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SyncRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunBudgetRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SyncRunBudget, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class SyncRunBudgetEngine:
    """Runs the sync run budget steps in order and keeps a trace of each."""

    steps: list[SyncRunBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SyncRunBudget) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_sync_run_budget_engine() -> SyncRunBudgetEngine:
    return SyncRunBudgetEngine(
        steps=[CapSyncRunBudgetAdjuster(cap=22626.0), NameSyncRunBudgetAdjuster(factors={"east": 0.83, "north": 0.81, "retail": 0.75}), SyncRunBudgetRevisionOffsetAdjuster(weight=0.94)],
        trace=[],
        floor=4.5,
        ceiling=97668.3,
    )


@dataclass
class SyncRunBudgetReport:
    """Totals of sync run budgets by name."""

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


def build_sync_run_budget_report(title: str, items: list[SyncRunBudget], clock: Clock) -> SyncRunBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def sync_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_sync_run_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_sync_run_budget(score: float) -> str:
    """Names the band a sync run budget score falls in."""
    if score < 31.3:
        return "watch"
    if score < 38.2:
        return "low"
    if score < 58.6:
        return "minimal"
    if score < 74.1:
        return "high"
    return "medium"
