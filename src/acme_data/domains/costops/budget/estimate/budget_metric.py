"""Budget metrics: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetMetricStatus(StrEnum):
    """Where a budget metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BudgetMetric:
    """The record of a budget metric and its current status."""

    code: str
    label: str
    timezone: str
    owner_team: str
    job_id: str
    channel: str
    amount: float
    status: BudgetMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BudgetMetricStatus) -> bool:
        match self.status:
            case BudgetMetricStatus.IDLE:
                return next_ == BudgetMetricStatus.DRAINING or next_ == BudgetMetricStatus.STOPPED
            case BudgetMetricStatus.WARMING:
                return next_ == BudgetMetricStatus.READY or next_ == BudgetMetricStatus.DRAINING
            case BudgetMetricStatus.READY:
                return next_ == BudgetMetricStatus.STOPPED
            case BudgetMetricStatus.DRAINING:
                match next_:
                    case BudgetMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> BudgetMetric:
        return BudgetMetric(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            owner_team=self.owner_team,
            job_id=self.job_id,
            channel=self.channel,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_budget_metric(code: str, label: str) -> BudgetMetric:
    """Starts a budget metric in status idle."""
    return BudgetMetric(
        code=code,
        label=label,
        timezone="",
        owner_team="",
        job_id="",
        channel="",
        amount=0.0,
        status=BudgetMetricStatus.IDLE,
    )


class BudgetMetricRule(Protocol):
    """A rule a budget metric must pass. Check returns its problems, or none."""

    def check(self, item: BudgetMetric) -> list[str]: ...


@dataclass
class BudgetMetricRequiredCodeRule:
    message: str

    def check(self, item: BudgetMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetMetricCodePrefixRule:
    prefix: str

    def check(self, item: BudgetMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetMetricCodeLengthRule:
    max_length: int

    def check(self, item: BudgetMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetMetricValidator:
    """Runs every rule of a budget metric."""

    rules: list[BudgetMetricRule]

    def validate(self, item: BudgetMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_metric_validator() -> BudgetMetricValidator:
    return BudgetMetricValidator(
        rules=[BudgetMetricRequiredCodeRule(message="budget metric needs an entry"), BudgetMetricCodePrefixRule(prefix="ACM"), BudgetMetricCodeLengthRule(max_length=16)],
    )


class BudgetMetricStore(Protocol):
    """Keeps budget metrics by code."""

    def find(self, code: str) -> BudgetMetric | None: ...

    def save(self, item: BudgetMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetMetric]: ...


@dataclass
class MemoryBudgetMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetMetric]
    order: list[str]

    def find(self, code: str) -> BudgetMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetMetric) -> None:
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

    def list(self) -> list[BudgetMetric]:
        out: list[BudgetMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_metric_store() -> BudgetMetricStore:
    return MemoryBudgetMetricStore(items={}, order=[])


@dataclass
class CachedBudgetMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetMetricStore
    entries: dict[str, BudgetMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetMetric]:
        return self.inner.list()


def new_cached_budget_metric_store(inner: MemoryBudgetMetricStore, ttl: int, clock: Clock) -> BudgetMetricStore:
    return CachedBudgetMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetMetricQuery:
    """Selects budget metrics. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetMetric) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetMetric]) -> list[BudgetMetric]:
        matched: list[BudgetMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_metrics(store: BudgetMetricStore, query: BudgetMetricQuery) -> list[BudgetMetric]:
    return query.apply(store.list())


@dataclass
class BudgetMetricManager:
    """Moves budget metrics through their life cycle and keeps a journal of what it did."""

    store: BudgetMetricStore
    validator: BudgetMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_budget_metric_manager(store: BudgetMetricStore, clock: Clock) -> BudgetMetricManager:
    return BudgetMetricManager(store=store, validator=default_budget_metric_validator(), clock=clock, journal=[])


def merge_budget_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_budget_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_budget_metric(score: float) -> str:
    """Names the band a budget metric score falls in."""
    if score < 21.0:
        return "high"
    if score < 50.7:
        return "minimal"
    if score < 56.1:
        return "low"
    if score < 62.9:
        return "watch"
    return "ok"


def normalize_budget_metric_code(code: str) -> str:
    """Puts a budget metric code in its canonical BM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BM-"):
        return clean
    return f"BM-{clean.replace(' ', '-')}"
