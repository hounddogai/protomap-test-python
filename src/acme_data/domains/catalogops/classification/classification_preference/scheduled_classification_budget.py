"""Scheduled classification budgets: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledClassificationBudgetStatus(StrEnum):
    """Where a scheduled classification budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledClassificationBudget:
    """A scheduled classification budget as the classification team keeps it."""

    code: str
    label: str
    maximum: float
    sample_rate: float
    weight: float
    status: ScheduledClassificationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledClassificationBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledClassificationBudgetStatus) -> bool:
        match self.status:
            case ScheduledClassificationBudgetStatus.IDLE:
                return next_ == ScheduledClassificationBudgetStatus.READY
            case ScheduledClassificationBudgetStatus.WARMING:
                return next_ == ScheduledClassificationBudgetStatus.STOPPED
            case ScheduledClassificationBudgetStatus.READY:
                return next_ == ScheduledClassificationBudgetStatus.DRAINING or next_ == ScheduledClassificationBudgetStatus.STOPPED
            case ScheduledClassificationBudgetStatus.DRAINING:
                match next_:
                    case ScheduledClassificationBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledClassificationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled classification budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled classification budget'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.weight - self.sample_rate, 2)

    def copy(self) -> ScheduledClassificationBudget:
        return ScheduledClassificationBudget(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_classification_budget(code: str, label: str) -> ScheduledClassificationBudget:
    """Starts a scheduled classification budget in status idle."""
    return ScheduledClassificationBudget(
        code=code,
        label=label,
        maximum=0.0,
        sample_rate=0.0,
        weight=0.0,
        status=ScheduledClassificationBudgetStatus.IDLE,
    )


class ScheduledClassificationBudgetRule(Protocol):
    """A rule a scheduled classification budget must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledClassificationBudget) -> list[str]: ...


@dataclass
class ScheduledClassificationBudgetMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledClassificationBudget) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledClassificationBudgetLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledClassificationBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledClassificationBudgetSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledClassificationBudget) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ScheduledClassificationBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledClassificationBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledClassificationBudgetRequiredCodeRule:
    message: str

    def check(self, item: ScheduledClassificationBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledClassificationBudgetValidator:
    """Runs every rule of a scheduled classification budget."""

    rules: list[ScheduledClassificationBudgetRule]

    def validate(self, item: ScheduledClassificationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledClassificationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledClassificationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_classification_budget_validator() -> ScheduledClassificationBudgetValidator:
    return ScheduledClassificationBudgetValidator(
        rules=[ScheduledClassificationBudgetMaximumRangeRule(min=0.2, max=3762.7), ScheduledClassificationBudgetLabelLengthRule(max_length=255), ScheduledClassificationBudgetSampleRateRangeRule(min=8.9, max=4510.8), ScheduledClassificationBudgetCodePrefixRule(prefix="ACM"), ScheduledClassificationBudgetRequiredCodeRule(message="scheduled classification budget needs an entry")],
    )


class ScheduledClassificationBudgetStore(Protocol):
    """Keeps scheduled classification budgets by code."""

    def find(self, code: str) -> ScheduledClassificationBudget | None: ...

    def save(self, item: ScheduledClassificationBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledClassificationBudget]: ...


@dataclass
class MemoryScheduledClassificationBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledClassificationBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledClassificationBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledClassificationBudget) -> None:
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

    def list(self) -> list[ScheduledClassificationBudget]:
        out: list[ScheduledClassificationBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_classification_budget_store() -> ScheduledClassificationBudgetStore:
    return MemoryScheduledClassificationBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledClassificationBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledClassificationBudgetStore
    entries: dict[str, ScheduledClassificationBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledClassificationBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledClassificationBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledClassificationBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledClassificationBudget]:
        return self.inner.list()


def new_cached_scheduled_classification_budget_store(
    inner: MemoryScheduledClassificationBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledClassificationBudgetStore:
    return CachedScheduledClassificationBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledClassificationBudgetQuery:
    """Selects scheduled classification budgets. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledClassificationBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledClassificationBudget]) -> list[ScheduledClassificationBudget]:
        matched: list[ScheduledClassificationBudget] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_classification_budgets(
    store: ScheduledClassificationBudgetStore,
    query: ScheduledClassificationBudgetQuery,
) -> list[ScheduledClassificationBudget]:
    return query.apply(store.list())


@dataclass
class ScheduledClassificationBudgetView:
    """How screens and exports show a scheduled classification budget."""

    code_text: str
    label_text: str
    maximum: str
    sample_rate: str
    weight: str
    status_label: str


def to_scheduled_classification_budget_view(
    item: ScheduledClassificationBudget,
) -> ScheduledClassificationBudgetView:
    return ScheduledClassificationBudgetView(
        code_text=item.code,
        label_text=item.label,
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_classification_budget_views(
    items: list[ScheduledClassificationBudget],
) -> list[ScheduledClassificationBudgetView]:
    views: list[ScheduledClassificationBudgetView] = []
    for item in items:
        views.append(to_scheduled_classification_budget_view(item))
    return views


def sum_scheduled_classification_budget_view(view: ScheduledClassificationBudgetView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_sample_rate = float(view.sample_rate)
    parsed_weight = float(view.weight)
    return parsed_maximum + parsed_sample_rate + parsed_weight


def scheduled_classification_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_scheduled_classification_budget(score: float) -> str:
    """Names the band a scheduled classification budget score falls in."""
    if score < 28.4:
        return "high"
    if score < 30.2:
        return "elevated"
    if score < 68.2:
        return "critical"
    if score < 77.6:
        return "ok"
    return "medium"
