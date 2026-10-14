"""Fallback parameter reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackParameterReviewStatus(StrEnum):
    """Where a fallback parameter review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackParameterReview:
    """The record of a fallback parameter review and its current status."""

    code: str
    name: str
    pinned: bool
    cost: float
    approved: bool
    budget: float
    maximum: float
    batch_size: int
    capacity: int
    retries: int
    status: FallbackParameterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterReviewStatus) -> bool:
        match self.status:
            case FallbackParameterReviewStatus.PLANNED:
                return next_ == FallbackParameterReviewStatus.IN_PROGRESS or next_ == FallbackParameterReviewStatus.CANCELLED
            case FallbackParameterReviewStatus.SCHEDULED:
                match next_:
                    case FallbackParameterReviewStatus.IN_PROGRESS:
                        return True
                return False
            case FallbackParameterReviewStatus.IN_PROGRESS:
                return next_ == FallbackParameterReviewStatus.COMPLETED or next_ == FallbackParameterReviewStatus.CANCELLED
            case FallbackParameterReviewStatus.COMPLETED:
                match next_:
                    case FallbackParameterReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackParameterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.cost - float(self.batch_size), 2)

    def copy(self) -> FallbackParameterReview:
        return FallbackParameterReview(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            cost=self.cost,
            approved=self.approved,
            budget=self.budget,
            maximum=self.maximum,
            batch_size=self.batch_size,
            capacity=self.capacity,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_parameter_review(code: str, name: str) -> FallbackParameterReview:
    """Starts a fallback parameter review in status planned."""
    return FallbackParameterReview(
        code=code,
        name=name,
        pinned=False,
        cost=0.0,
        approved=False,
        budget=0.0,
        maximum=0.0,
        batch_size=0,
        capacity=0,
        retries=0,
        status=FallbackParameterReviewStatus.PLANNED,
    )


class FallbackParameterReviewRule(Protocol):
    """A rule a fallback parameter review must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterReview) -> list[str]: ...


@dataclass
class FallbackParameterReviewCodeLengthRule:
    max_length: int

    def check(self, item: FallbackParameterReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackParameterReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class FallbackParameterReviewBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FallbackParameterReview) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class FallbackParameterReviewBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackParameterReview) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackParameterReviewValidator:
    """Runs every rule of a fallback parameter review."""

    rules: list[FallbackParameterReviewRule]

    def validate(self, item: FallbackParameterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackParameterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_review_validator() -> FallbackParameterReviewValidator:
    return FallbackParameterReviewValidator(
        rules=[FallbackParameterReviewCodeLengthRule(max_length=86400), FallbackParameterReviewAllowedCodeRule(allowed=["legacy", "default"]), FallbackParameterReviewBudgetRangeRule(min=1.1, max=2288.3), FallbackParameterReviewBatchSizeRangeRule(min=32, max=3600)],
    )


class FallbackParameterReviewStore(Protocol):
    """Keeps fallback parameter reviews by code."""

    def find(self, code: str) -> FallbackParameterReview | None: ...

    def save(self, item: FallbackParameterReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterReview]: ...


@dataclass
class MemoryFallbackParameterReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterReview]
    order: list[str]

    def find(self, code: str) -> FallbackParameterReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterReview) -> None:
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

    def list(self) -> list[FallbackParameterReview]:
        out: list[FallbackParameterReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_review_store() -> FallbackParameterReviewStore:
    return MemoryFallbackParameterReviewStore(items={}, order=[])


@dataclass
class CachedFallbackParameterReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterReviewStore
    entries: dict[str, FallbackParameterReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterReview]:
        return self.inner.list()


def new_cached_fallback_parameter_review_store(
    inner: MemoryFallbackParameterReviewStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterReviewStore:
    return CachedFallbackParameterReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterReviewQuery:
    """Selects fallback parameter reviews. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterReview]) -> list[FallbackParameterReview]:
        matched: list[FallbackParameterReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_reviews(
    store: FallbackParameterReviewStore,
    query: FallbackParameterReviewQuery,
) -> list[FallbackParameterReview]:
    return query.apply(store.list())


class FallbackParameterReviewStep(Protocol):
    """One step of the fallback parameter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackParameterReview, value: float) -> float: ...


@dataclass
class FlaggedFallbackParameterReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackParameterReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackParameterReviewMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: FallbackParameterReview, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredFallbackParameterReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackParameterReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameFallbackParameterReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackParameterReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackParameterReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackParameterReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackParameterReviewEngine:
    """Runs the fallback parameter review steps in order and keeps a trace of each."""

    steps: list[FallbackParameterReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackParameterReview) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[FallbackParameterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_parameter_review_engine(flags: Registry) -> FallbackParameterReviewEngine:
    return FallbackParameterReviewEngine(
        steps=[FlaggedFallbackParameterReviewAdjuster(flags=flags, flag="fallback-parameter-review-pending", percent=3.5), FallbackParameterReviewMaximumOffsetAdjuster(weight=1.85), TieredFallbackParameterReviewAdjuster(bounds=[3227.0, 4795.0, 5444.0, 9544.0], rates=[0.98, 1.02, 0.85, 1.16]), NameFallbackParameterReviewAdjuster(factors={"east": 1.36, "online": 1.29}), PercentFallbackParameterReviewAdjuster(percent=-9.3)],
        trace=[],
        floor=2.2,
        ceiling=94283.6,
    )


@dataclass
class FallbackParameterReviewView:
    """How screens and exports show a fallback parameter review."""

    code_text: str
    name: str
    pinned_text: str
    cost: str
    approved: str
    budget_text: str
    maximum: str
    batch_size_text: str
    capacity: str
    retries: str
    status_label: str


def to_fallback_parameter_review_view(item: FallbackParameterReview) -> FallbackParameterReviewView:
    return FallbackParameterReviewView(
        code_text=truncate(item.code, 80),
        name=item.name,
        pinned_text=f"{item.pinned}",
        cost=format(item.cost, ".2f"),
        approved=f"{item.approved}",
        budget_text=format(item.budget, ".2f"),
        maximum=format(item.maximum, ".2f"),
        batch_size_text=str(item.batch_size),
        capacity=str(item.capacity),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_parameter_review_views(items: list[FallbackParameterReview]) -> list[FallbackParameterReviewView]:
    views: list[FallbackParameterReviewView] = []
    for item in items:
        views.append(to_fallback_parameter_review_view(item))
    return views


def sum_fallback_parameter_review_view(view: FallbackParameterReviewView) -> float:
    parsed_cost = float(view.cost)
    parsed_budget = float(view.budget_text)
    parsed_maximum = float(view.maximum)
    return parsed_cost + parsed_budget + parsed_maximum


@dataclass
class FallbackParameterReviewReport:
    """Totals of fallback parameter reviews by name."""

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


def build_fallback_parameter_review_report(
    title: str,
    items: list[FallbackParameterReview],
    clock: Clock,
) -> FallbackParameterReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackParameterReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackParameterReviewService:
    """Moves fallback parameter reviews through their life cycle and keeps a journal of what it did."""

    store: FallbackParameterReviewStore
    validator: FallbackParameterReviewValidator
    clock: Clock
    journal: list[str]
    engine: FallbackParameterReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter review {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackParameterReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackParameterReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback parameter review {code} not found")
        result = self.engine.price(item)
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


def new_fallback_parameter_review_service(
    store: FallbackParameterReviewStore,
    clock: Clock,
    flags: Registry,
) -> FallbackParameterReviewService:
    return FallbackParameterReviewService(
        store=store,
        validator=default_fallback_parameter_review_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_parameter_review_engine(flags),
    )


def probe_fallback_parameter_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-parameter-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_parameter_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95789.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95789.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_parameter_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_parameter_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
