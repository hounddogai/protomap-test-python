"""Lenient replay budgets: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientReplayBudgetStatus(StrEnum):
    """Where a lenient replay budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientReplayBudget:
    """A lenient replay budget. Its code is unique within a tenant."""

    code: str
    title: str
    active: bool
    starts_at: int
    sequence: int
    retries: int
    job_id: str
    status: LenientReplayBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientReplayBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientReplayBudgetStatus) -> bool:
        match self.status:
            case LenientReplayBudgetStatus.NEW:
                match next_:
                    case LenientReplayBudgetStatus.QUEUED:
                        return True
                return False
            case LenientReplayBudgetStatus.QUEUED:
                return next_ == LenientReplayBudgetStatus.DONE
            case LenientReplayBudgetStatus.RUNNING:
                return next_ == LenientReplayBudgetStatus.FAILED
            case LenientReplayBudgetStatus.DONE:
                return next_ == LenientReplayBudgetStatus.FAILED
        return False

    def move_to(self, next_: LenientReplayBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient replay budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.starts_at) + float(self.retries), 2)

    def copy(self) -> LenientReplayBudget:
        return LenientReplayBudget(
            code=self.code,
            title=self.title,
            active=self.active,
            starts_at=self.starts_at,
            sequence=self.sequence,
            retries=self.retries,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_replay_budget(code: str, title: str) -> LenientReplayBudget:
    """Starts a lenient replay budget in status new."""
    return LenientReplayBudget(
        code=code,
        title=title,
        active=False,
        starts_at=0,
        sequence=0,
        retries=0,
        job_id="",
        status=LenientReplayBudgetStatus.NEW,
    )


class LenientReplayBudgetRule(Protocol):
    """A rule a lenient replay budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientReplayBudget) -> list[str]: ...


@dataclass
class LenientReplayBudgetRequiredJobIdRule:
    message: str

    def check(self, item: LenientReplayBudget) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientReplayBudgetRequiredCodeRule:
    message: str

    def check(self, item: LenientReplayBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientReplayBudgetRequiredTitleRule:
    message: str

    def check(self, item: LenientReplayBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientReplayBudgetValidator:
    """Runs every rule of a lenient replay budget."""

    rules: list[LenientReplayBudgetRule]

    def validate(self, item: LenientReplayBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientReplayBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientReplayBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_replay_budget_validator() -> LenientReplayBudgetValidator:
    return LenientReplayBudgetValidator(
        rules=[LenientReplayBudgetRequiredJobIdRule(message="lenient replay budget needs an entry"), LenientReplayBudgetRequiredCodeRule(message="lenient replay budget needs an entry"), LenientReplayBudgetRequiredTitleRule(message="lenient replay budget needs this field")],
    )


class LenientReplayBudgetStore(Protocol):
    """Keeps lenient replay budgets by code."""

    def find(self, code: str) -> LenientReplayBudget | None: ...

    def save(self, item: LenientReplayBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientReplayBudget]: ...


@dataclass
class MemoryLenientReplayBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientReplayBudget]
    order: list[str]

    def find(self, code: str) -> LenientReplayBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientReplayBudget) -> None:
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

    def list(self) -> list[LenientReplayBudget]:
        out: list[LenientReplayBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_replay_budget_store() -> LenientReplayBudgetStore:
    return MemoryLenientReplayBudgetStore(items={}, order=[])


@dataclass
class CachedLenientReplayBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientReplayBudgetStore
    entries: dict[str, LenientReplayBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientReplayBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientReplayBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientReplayBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientReplayBudget]:
        return self.inner.list()


def new_cached_lenient_replay_budget_store(
    inner: MemoryLenientReplayBudgetStore,
    ttl: int,
    clock: Clock,
) -> LenientReplayBudgetStore:
    return CachedLenientReplayBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientReplayBudgetQuery:
    """Selects lenient replay budgets. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientReplayBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientReplayBudget]) -> list[LenientReplayBudget]:
        matched: list[LenientReplayBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_replay_budgets(
    store: LenientReplayBudgetStore,
    query: LenientReplayBudgetQuery,
) -> list[LenientReplayBudget]:
    return query.apply(store.list())


@dataclass
class LenientReplayBudgetView:
    """How screens and exports show a lenient replay budget."""

    code_text: str
    title: str
    active: str
    starts_at: str
    sequence: str
    retries: str
    job_id: str
    status_label: str


def to_lenient_replay_budget_view(item: LenientReplayBudget) -> LenientReplayBudgetView:
    return LenientReplayBudgetView(
        code_text=item.code,
        title=item.title,
        active=f"{item.active}",
        starts_at=str(item.starts_at),
        sequence=str(item.sequence),
        retries=str(item.retries),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_replay_budget_views(items: list[LenientReplayBudget]) -> list[LenientReplayBudgetView]:
    views: list[LenientReplayBudgetView] = []
    for item in items:
        views.append(to_lenient_replay_budget_view(item))
    return views


def sum_lenient_replay_budget_view(view: LenientReplayBudgetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sequence = int(view.sequence)
    parsed_retries = int(view.retries)
    return float(parsed_starts_at) + float(parsed_sequence) + float(parsed_retries)


@dataclass
class LenientReplayBudgetReport:
    """Totals of lenient replay budgets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_replay_budget_report(
    title: str,
    items: list[LenientReplayBudget],
    clock: Clock,
) -> LenientReplayBudgetReport:
    groups: dict[str, list[LenientReplayBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientReplayBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return LenientReplayBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_replay_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_replay_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_lenient_replay_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-replay-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
