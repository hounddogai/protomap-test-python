"""Idle cluster estimates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterEstimateStatus(StrEnum):
    """Where a idle cluster estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IdleClusterEstimate:
    """The record of a idle cluster estimate and its current status."""

    code: str
    label: str
    currency: str
    row_count: int
    budget: float
    reviewer: str
    cost: float
    priority: int
    sequence: int
    window_days: int
    status: IdleClusterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterEstimateStatus) -> bool:
        match self.status:
            case IdleClusterEstimateStatus.IDLE:
                return next_ == IdleClusterEstimateStatus.STOPPED
            case IdleClusterEstimateStatus.WARMING:
                return next_ == IdleClusterEstimateStatus.READY or next_ == IdleClusterEstimateStatus.DRAINING
            case IdleClusterEstimateStatus.READY:
                return next_ == IdleClusterEstimateStatus.STOPPED
            case IdleClusterEstimateStatus.DRAINING:
                match next_:
                    case IdleClusterEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'idle cluster estimate'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.sequence) * self.budget, 2)

    def copy(self) -> IdleClusterEstimate:
        return IdleClusterEstimate(
            code=self.code,
            label=self.label,
            currency=self.currency,
            row_count=self.row_count,
            budget=self.budget,
            reviewer=self.reviewer,
            cost=self.cost,
            priority=self.priority,
            sequence=self.sequence,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_estimate(code: str, label: str) -> IdleClusterEstimate:
    """Starts a idle cluster estimate in status idle."""
    return IdleClusterEstimate(
        code=code,
        label=label,
        currency="",
        row_count=0,
        budget=0.0,
        reviewer="",
        cost=0.0,
        priority=0,
        sequence=0,
        window_days=0,
        status=IdleClusterEstimateStatus.IDLE,
    )


class IdleClusterEstimateRule(Protocol):
    """A rule a idle cluster estimate must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterEstimate) -> list[str]: ...


@dataclass
class IdleClusterEstimateRowCountRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterEstimate) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterEstimateCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterEstimateRequiredCurrencyRule:
    message: str

    def check(self, item: IdleClusterEstimate) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterEstimateCurrencyLengthRule:
    max_length: int

    def check(self, item: IdleClusterEstimate) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterEstimateRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterEstimateReviewerLengthRule:
    max_length: int

    def check(self, item: IdleClusterEstimate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterEstimateValidator:
    """Runs every rule of a idle cluster estimate."""

    rules: list[IdleClusterEstimateRule]

    def validate(self, item: IdleClusterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_estimate_validator() -> IdleClusterEstimateValidator:
    return IdleClusterEstimateValidator(
        rules=[IdleClusterEstimateRowCountRangeRule(min=1000, max=1000), IdleClusterEstimateCodeLengthRule(max_length=80), IdleClusterEstimateRequiredCurrencyRule(message="idle cluster estimate needs this field"), IdleClusterEstimateCurrencyLengthRule(max_length=64), IdleClusterEstimateRequiredCodeRule(message="idle cluster estimate needs a value"), IdleClusterEstimateReviewerLengthRule(max_length=3600)],
    )


class IdleClusterEstimateStore(Protocol):
    """Keeps idle cluster estimates by code."""

    def find(self, code: str) -> IdleClusterEstimate | None: ...

    def save(self, item: IdleClusterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterEstimate]: ...


@dataclass
class MemoryIdleClusterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterEstimate]
    order: list[str]

    def find(self, code: str) -> IdleClusterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterEstimate) -> None:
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

    def list(self) -> list[IdleClusterEstimate]:
        out: list[IdleClusterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_estimate_store() -> IdleClusterEstimateStore:
    return MemoryIdleClusterEstimateStore(items={}, order=[])


@dataclass
class CachedIdleClusterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterEstimateStore
    entries: dict[str, IdleClusterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterEstimate]:
        return self.inner.list()


def new_cached_idle_cluster_estimate_store(
    inner: MemoryIdleClusterEstimateStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterEstimateStore:
    return CachedIdleClusterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterEstimateQuery:
    """Selects idle cluster estimates. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterEstimate]) -> list[IdleClusterEstimate]:
        matched: list[IdleClusterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_estimates(
    store: IdleClusterEstimateStore,
    query: IdleClusterEstimateQuery,
) -> list[IdleClusterEstimate]:
    return query.apply(store.list())


@dataclass
class IdleClusterEstimateView:
    """How screens and exports show a idle cluster estimate."""

    code: str
    label: str
    currency: str
    row_count: str
    budget: str
    reviewer: str
    cost_text: str
    priority: str
    sequence: str
    window_days: str
    status_label: str


def to_idle_cluster_estimate_view(item: IdleClusterEstimate) -> IdleClusterEstimateView:
    return IdleClusterEstimateView(
        code=item.code,
        label=item.label,
        currency=truncate(item.currency, 64),
        row_count=str(item.row_count),
        budget=format(item.budget, ".2f"),
        reviewer=truncate(item.reviewer, 120),
        cost_text=format(item.cost, ".2f"),
        priority=str(item.priority),
        sequence=str(item.sequence),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_estimate_views(items: list[IdleClusterEstimate]) -> list[IdleClusterEstimateView]:
    views: list[IdleClusterEstimateView] = []
    for item in items:
        views.append(to_idle_cluster_estimate_view(item))
    return views


def sum_idle_cluster_estimate_view(view: IdleClusterEstimateView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_budget = float(view.budget)
    parsed_cost = float(view.cost_text)
    return float(parsed_row_count) + parsed_budget + parsed_cost


@dataclass
class IdleClusterEstimateReport:
    """Totals of idle cluster estimates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_idle_cluster_estimate_report(
    title: str,
    items: list[IdleClusterEstimate],
    clock: Clock,
) -> IdleClusterEstimateReport:
    groups: dict[str, list[IdleClusterEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return IdleClusterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterEstimateWorkflow:
    """Moves idle cluster estimates through their life cycle and keeps a journal of what it did."""

    store: IdleClusterEstimateStore
    validator: IdleClusterEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_idle_cluster_estimate_workflow(
    store: IdleClusterEstimateStore,
    clock: Clock,
) -> IdleClusterEstimateWorkflow:
    return IdleClusterEstimateWorkflow(
        store=store,
        validator=default_idle_cluster_estimate_validator(),
        clock=clock,
        journal=[],
    )


def idle_cluster_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def idle_cluster_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14625.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14625.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_idle_cluster_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_idle_cluster_estimate(score: float) -> str:
    """Names the band a idle cluster estimate score falls in."""
    if score < 51.3:
        return "critical"
    if score < 53.5:
        return "watch"
    if score < 80.9:
        return "minimal"
    return "elevated"
