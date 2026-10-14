"""Notebook metrics: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookMetricStatus(StrEnum):
    """Where a notebook metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookMetric:
    """A notebook metric. Its code is unique within a tenant."""

    code: str
    title: str
    retries: int
    watermark: int
    limit: int
    approved: bool
    accuracy: float
    revision: int
    cost: float
    status: NotebookMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookMetricStatus) -> bool:
        match self.status:
            case NotebookMetricStatus.OPEN:
                match next_:
                    case NotebookMetricStatus.RESOLVED:
                        return True
                return False
            case NotebookMetricStatus.IN_REVIEW:
                match next_:
                    case NotebookMetricStatus.ARCHIVED:
                        return True
                return False
            case NotebookMetricStatus.RESOLVED:
                match next_:
                    case NotebookMetricStatus.ARCHIVED:
                        return True
                return False
            case NotebookMetricStatus.REOPENED:
                return next_ == NotebookMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: NotebookMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.revision) * self.accuracy, 2)

    def copy(self) -> NotebookMetric:
        return NotebookMetric(
            code=self.code,
            title=self.title,
            retries=self.retries,
            watermark=self.watermark,
            limit=self.limit,
            approved=self.approved,
            accuracy=self.accuracy,
            revision=self.revision,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_metric(code: str, title: str) -> NotebookMetric:
    """Starts a notebook metric in status open."""
    return NotebookMetric(
        code=code,
        title=title,
        retries=0,
        watermark=0,
        limit=0,
        approved=False,
        accuracy=0.0,
        revision=0,
        cost=0.0,
        status=NotebookMetricStatus.OPEN,
    )


class NotebookMetricRule(Protocol):
    """A rule a notebook metric must pass. Check returns its problems, or none."""

    def check(self, item: NotebookMetric) -> list[str]: ...


@dataclass
class NotebookMetricCodePrefixRule:
    prefix: str

    def check(self, item: NotebookMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: NotebookMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class NotebookMetricRequiredTitleRule:
    message: str

    def check(self, item: NotebookMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookMetricApprovedGuardRule:
    limit: int

    def check(self, item: NotebookMetric) -> list[str]:
        if item.approved and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while approved"]
        return []


@dataclass
class NotebookMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: NotebookMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class NotebookMetricTitleLengthRule:
    max_length: int

    def check(self, item: NotebookMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookMetricValidator:
    """Runs every rule of a notebook metric."""

    rules: list[NotebookMetricRule]

    def validate(self, item: NotebookMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_metric_validator() -> NotebookMetricValidator:
    return NotebookMetricValidator(
        rules=[NotebookMetricCodePrefixRule(prefix="Q"), NotebookMetricAllowedTitleRule(allowed=["batched"]), NotebookMetricRequiredTitleRule(message="notebook metric needs an entry"), NotebookMetricApprovedGuardRule(limit=32), NotebookMetricLimitRangeRule(min=16, max=16), NotebookMetricTitleLengthRule(max_length=64)],
    )


class NotebookMetricStore(Protocol):
    """Keeps notebook metrics by code."""

    def find(self, code: str) -> NotebookMetric | None: ...

    def save(self, item: NotebookMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookMetric]: ...


@dataclass
class MemoryNotebookMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookMetric]
    order: list[str]

    def find(self, code: str) -> NotebookMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookMetric) -> None:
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

    def list(self) -> list[NotebookMetric]:
        out: list[NotebookMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_metric_store() -> NotebookMetricStore:
    return MemoryNotebookMetricStore(items={}, order=[])


@dataclass
class CachedNotebookMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookMetricStore
    entries: dict[str, NotebookMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookMetric]:
        return self.inner.list()


def new_cached_notebook_metric_store(
    inner: MemoryNotebookMetricStore,
    ttl: int,
    clock: Clock,
) -> NotebookMetricStore:
    return CachedNotebookMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookMetricQuery:
    """Selects notebook metrics. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookMetric]) -> list[NotebookMetric]:
        matched: list[NotebookMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_metrics(store: NotebookMetricStore, query: NotebookMetricQuery) -> list[NotebookMetric]:
    return query.apply(store.list())


class NotebookMetricAdjuster(Protocol):
    """One step of the notebook metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookMetric, value: float) -> float: ...


@dataclass
class RoundingNotebookMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumNotebookMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedNotebookMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentNotebookMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookMetricEngine:
    """Runs the notebook metric steps in order and keeps a trace of each."""

    steps: list[NotebookMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: NotebookMetric) -> float:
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

    def evaluate_all(self, items: list[NotebookMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_notebook_metric_engine(flags: Registry) -> NotebookMetricEngine:
    return NotebookMetricEngine(
        steps=[RoundingNotebookMetricAdjuster(step=1.0), MinimumNotebookMetricAdjuster(minimum=25.0), FlaggedNotebookMetricAdjuster(flags=flags, flag="notebook-metric-rolling", percent=1.0), PercentNotebookMetricAdjuster(percent=16.8), TieredNotebookMetricAdjuster(bounds=[2840.0, 6603.0, 8168.0], rates=[0.9, 1.07, 1.14])],
        trace=[],
        floor=0.1,
        ceiling=49353.0,
    )


def notebook_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81429.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81429.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_notebook_metric_code(code: str) -> str:
    """Puts a notebook metric code in its canonical NM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NM-"):
        return clean
    return f"NM-{clean.replace(' ', '-')}"


def notebook_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_notebook_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
