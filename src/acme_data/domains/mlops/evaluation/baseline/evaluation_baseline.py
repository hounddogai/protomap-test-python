"""Evaluation baselines: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class EvaluationBaselineStatus(StrEnum):
    """Where a evaluation baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class EvaluationBaseline:
    """A evaluation baseline. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    weight: float
    capacity: int
    window_days: int
    threshold: float
    status: EvaluationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: EvaluationBaselineStatus) -> bool:
        match self.status:
            case EvaluationBaselineStatus.IDLE:
                return next_ == EvaluationBaselineStatus.DRAINING
            case EvaluationBaselineStatus.WARMING:
                match next_:
                    case EvaluationBaselineStatus.READY | EvaluationBaselineStatus.DRAINING:
                        return True
                return False
            case EvaluationBaselineStatus.READY:
                match next_:
                    case EvaluationBaselineStatus.DRAINING:
                        return True
                return False
            case EvaluationBaselineStatus.DRAINING:
                match next_:
                    case EvaluationBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.threshold - float(self.capacity), 2)

    def copy(self) -> EvaluationBaseline:
        return EvaluationBaseline(
            code=self.code,
            title=self.title,
            summary=self.summary,
            weight=self.weight,
            capacity=self.capacity,
            window_days=self.window_days,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_baseline(code: str, title: str) -> EvaluationBaseline:
    """Starts a evaluation baseline in status idle."""
    return EvaluationBaseline(
        code=code,
        title=title,
        summary="",
        weight=0.0,
        capacity=0,
        window_days=0,
        threshold=0.0,
        status=EvaluationBaselineStatus.IDLE,
    )


class EvaluationBaselineRule(Protocol):
    """A rule a evaluation baseline must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationBaseline) -> list[str]: ...


@dataclass
class EvaluationBaselineSummaryLengthRule:
    max_length: int

    def check(self, item: EvaluationBaseline) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationBaselineCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationBaselineCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationBaselineThresholdRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationBaseline) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class EvaluationBaselineRequiredTitleRule:
    message: str

    def check(self, item: EvaluationBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationBaselineRequiredCodeRule:
    message: str

    def check(self, item: EvaluationBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationBaselineValidator:
    """Runs every rule of a evaluation baseline."""

    rules: list[EvaluationBaselineRule]

    def validate(self, item: EvaluationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_baseline_validator() -> EvaluationBaselineValidator:
    return EvaluationBaselineValidator(
        rules=[EvaluationBaselineSummaryLengthRule(max_length=120), EvaluationBaselineCodePrefixRule(prefix="X"), EvaluationBaselineCodeLengthRule(max_length=255), EvaluationBaselineThresholdRangeRule(min=7.3, max=1656.5), EvaluationBaselineRequiredTitleRule(message="evaluation baseline needs this field"), EvaluationBaselineRequiredCodeRule(message="evaluation baseline needs a value")],
    )


class EvaluationBaselineStore(Protocol):
    """Keeps evaluation baselines by code."""

    def find(self, code: str) -> EvaluationBaseline | None: ...

    def save(self, item: EvaluationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationBaseline]: ...


@dataclass
class MemoryEvaluationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationBaseline]
    order: list[str]

    def find(self, code: str) -> EvaluationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationBaseline) -> None:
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

    def list(self) -> list[EvaluationBaseline]:
        out: list[EvaluationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_baseline_store() -> EvaluationBaselineStore:
    return MemoryEvaluationBaselineStore(items={}, order=[])


@dataclass
class CachedEvaluationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationBaselineStore
    entries: dict[str, EvaluationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationBaseline]:
        return self.inner.list()


def new_cached_evaluation_baseline_store(
    inner: MemoryEvaluationBaselineStore,
    ttl: int,
    clock: Clock,
) -> EvaluationBaselineStore:
    return CachedEvaluationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationBaselineQuery:
    """Selects evaluation baselines. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationBaseline]) -> list[EvaluationBaseline]:
        matched: list[EvaluationBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_baselines(
    store: EvaluationBaselineStore,
    query: EvaluationBaselineQuery,
) -> list[EvaluationBaseline]:
    return query.apply(store.list())


class EvaluationBaselineModifier(Protocol):
    """One step of the evaluation baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationBaseline, value: float) -> float: ...


@dataclass
class TieredEvaluationBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleEvaluationBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: EvaluationBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentEvaluationBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationBaselineEngine:
    """Runs the evaluation baseline steps in order and keeps a trace of each."""

    steps: list[EvaluationBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationBaseline) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_baseline_engine() -> EvaluationBaselineEngine:
    return EvaluationBaselineEngine(
        steps=[TieredEvaluationBaselineAdjuster(bounds=[861.0, 1106.0, 6441.0, 8463.0], rates=[0.99, 0.86, 0.97, 1.15]), TitleEvaluationBaselineAdjuster(factors={"retail": 0.76, "central": 0.75}), PercentEvaluationBaselineAdjuster(percent=0.1)],
        trace=[],
        floor=4.4,
        ceiling=10870.1,
    )


@dataclass
class EvaluationBaselineView:
    """How screens and exports show a evaluation baseline."""

    code: str
    title_text: str
    summary: str
    weight: str
    capacity_text: str
    window_days: str
    threshold_text: str
    status_label: str


def to_evaluation_baseline_view(item: EvaluationBaseline) -> EvaluationBaselineView:
    return EvaluationBaselineView(
        code=item.code,
        title_text=item.title,
        summary=truncate(item.summary, 120),
        weight=format(item.weight, ".2f"),
        capacity_text=str(item.capacity),
        window_days=str(item.window_days),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_baseline_views(items: list[EvaluationBaseline]) -> list[EvaluationBaselineView]:
    views: list[EvaluationBaselineView] = []
    for item in items:
        views.append(to_evaluation_baseline_view(item))
    return views


def sum_evaluation_baseline_view(view: EvaluationBaselineView) -> float:
    parsed_weight = float(view.weight)
    parsed_capacity = int(view.capacity_text)
    parsed_window_days = int(view.window_days)
    return parsed_weight + float(parsed_capacity) + float(parsed_window_days)


def evaluation_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def evaluation_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15294.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15294.0:
            break
        spent += amount
        accepted += 1
    return accepted
