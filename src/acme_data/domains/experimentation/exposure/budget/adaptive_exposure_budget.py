"""Adaptive exposure budgets: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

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


class AdaptiveExposureBudgetStatus(StrEnum):
    """Where a adaptive exposure budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveExposureBudget:
    """A adaptive exposure budget as the exposure team keeps it."""

    code: str
    title: str
    capacity: int
    version: int
    locale: str
    name: str
    duration_minutes: int
    status: AdaptiveExposureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExposureBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExposureBudgetStatus) -> bool:
        match self.status:
            case AdaptiveExposureBudgetStatus.OPEN:
                return next_ == AdaptiveExposureBudgetStatus.RESOLVED or next_ == AdaptiveExposureBudgetStatus.REOPENED
            case AdaptiveExposureBudgetStatus.IN_REVIEW:
                match next_:
                    case AdaptiveExposureBudgetStatus.RESOLVED | AdaptiveExposureBudgetStatus.REOPENED:
                        return True
                return False
            case AdaptiveExposureBudgetStatus.RESOLVED:
                return next_ == AdaptiveExposureBudgetStatus.REOPENED
            case AdaptiveExposureBudgetStatus.REOPENED:
                return next_ == AdaptiveExposureBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveExposureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive exposure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.capacity) * float(self.duration_minutes), 2)

    def copy(self) -> AdaptiveExposureBudget:
        return AdaptiveExposureBudget(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            version=self.version,
            locale=self.locale,
            name=self.name,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_exposure_budget(code: str, title: str) -> AdaptiveExposureBudget:
    """Starts a adaptive exposure budget in status open."""
    return AdaptiveExposureBudget(
        code=code,
        title=title,
        capacity=0,
        version=0,
        locale="",
        name="",
        duration_minutes=0,
        status=AdaptiveExposureBudgetStatus.OPEN,
    )


class AdaptiveExposureBudgetRule(Protocol):
    """A rule a adaptive exposure budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExposureBudget) -> list[str]: ...


@dataclass
class AdaptiveExposureBudgetRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveExposureBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureBudgetNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureBudgetTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureBudgetAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: AdaptiveExposureBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is too long"]
        return []


@dataclass
class AdaptiveExposureBudgetCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureBudgetValidator:
    """Runs every rule of a adaptive exposure budget."""

    rules: list[AdaptiveExposureBudgetRule]

    def validate(self, item: AdaptiveExposureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveExposureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExposureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_exposure_budget_validator() -> AdaptiveExposureBudgetValidator:
    return AdaptiveExposureBudgetValidator(
        rules=[AdaptiveExposureBudgetRequiredTitleRule(message="adaptive exposure budget needs this field"), AdaptiveExposureBudgetNameLengthRule(max_length=1000), AdaptiveExposureBudgetTitleLengthRule(max_length=86400), AdaptiveExposureBudgetAllowedLocaleRule(allowed=[]), AdaptiveExposureBudgetCodeLengthRule(max_length=1000)],
    )


class AdaptiveExposureBudgetStore(Protocol):
    """Keeps adaptive exposure budgets by code."""

    def find(self, code: str) -> AdaptiveExposureBudget | None: ...

    def save(self, item: AdaptiveExposureBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExposureBudget]: ...


@dataclass
class MemoryAdaptiveExposureBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExposureBudget]
    order: list[str]

    def find(self, code: str) -> AdaptiveExposureBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExposureBudget) -> None:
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

    def list(self) -> list[AdaptiveExposureBudget]:
        out: list[AdaptiveExposureBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_exposure_budget_store() -> AdaptiveExposureBudgetStore:
    return MemoryAdaptiveExposureBudgetStore(items={}, order=[])


@dataclass
class CachedAdaptiveExposureBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExposureBudgetStore
    entries: dict[str, AdaptiveExposureBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExposureBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExposureBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExposureBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExposureBudget]:
        return self.inner.list()


def new_cached_adaptive_exposure_budget_store(
    inner: MemoryAdaptiveExposureBudgetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExposureBudgetStore:
    return CachedAdaptiveExposureBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExposureBudgetQuery:
    """Selects adaptive exposure budgets. Empty fields match all."""

    locale: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExposureBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExposureBudget]) -> list[AdaptiveExposureBudget]:
        matched: list[AdaptiveExposureBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_exposure_budgets(
    store: AdaptiveExposureBudgetStore,
    query: AdaptiveExposureBudgetQuery,
) -> list[AdaptiveExposureBudget]:
    return query.apply(store.list())


class AdaptiveExposureBudgetModifier(Protocol):
    """One step of the adaptive exposure budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExposureBudget, value: float) -> float: ...


@dataclass
class TieredAdaptiveExposureBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExposureBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveExposureBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExposureBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveExposureBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExposureBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExposureBudgetEngine:
    """Runs the adaptive exposure budget steps in order and keeps a trace of each."""

    steps: list[AdaptiveExposureBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExposureBudget) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveExposureBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_exposure_budget_engine(flags: Registry) -> AdaptiveExposureBudgetEngine:
    return AdaptiveExposureBudgetEngine(
        steps=[TieredAdaptiveExposureBudgetAdjuster(bounds=[2570.0, 3210.0, 5766.0, 9781.0], rates=[1.08, 0.89, 1.03, 1.07]), RoundingAdaptiveExposureBudgetAdjuster(step=5.0), FlaggedAdaptiveExposureBudgetAdjuster(flags=flags, flag="adaptive-exposure-budget-weighted", percent=4.2)],
        trace=[],
        floor=2.6,
        ceiling=11147.8,
    )


@dataclass
class AdaptiveExposureBudgetView:
    """How screens and exports show a adaptive exposure budget."""

    code_text: str
    title: str
    capacity: str
    version: str
    locale: str
    name: str
    duration_minutes_text: str
    status_label: str


def to_adaptive_exposure_budget_view(item: AdaptiveExposureBudget) -> AdaptiveExposureBudgetView:
    return AdaptiveExposureBudgetView(
        code_text=item.code,
        title=item.title,
        capacity=str(item.capacity),
        version=str(item.version),
        locale=item.locale,
        name=item.name,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_exposure_budget_views(items: list[AdaptiveExposureBudget]) -> list[AdaptiveExposureBudgetView]:
    views: list[AdaptiveExposureBudgetView] = []
    for item in items:
        views.append(to_adaptive_exposure_budget_view(item))
    return views


def sum_adaptive_exposure_budget_view(view: AdaptiveExposureBudgetView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_version = int(view.version)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_capacity) + float(parsed_version) + float(parsed_duration_minutes)


@dataclass
class AdaptiveExposureBudgetDesk:
    """Moves adaptive exposure budgets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExposureBudgetStore
    validator: AdaptiveExposureBudgetValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExposureBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExposureBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExposureBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_adaptive_exposure_budget_desk(
    store: AdaptiveExposureBudgetStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExposureBudgetDesk:
    return AdaptiveExposureBudgetDesk(
        store=store,
        validator=default_adaptive_exposure_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_exposure_budget_engine(flags),
    )


def adaptive_exposure_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60992.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60992.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_exposure_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-exposure-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_exposure_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
