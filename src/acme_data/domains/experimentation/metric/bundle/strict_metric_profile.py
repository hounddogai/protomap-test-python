"""Strict metric profiles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictMetricProfileStatus(StrEnum):
    """Where a strict metric profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictMetricProfile:
    """A strict metric profile. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    label: str
    budget: float
    status: StrictMetricProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricProfileStatus) -> bool:
        match self.status:
            case StrictMetricProfileStatus.CREATED:
                return next_ == StrictMetricProfileStatus.PUBLISHED
            case StrictMetricProfileStatus.VALIDATED:
                return next_ == StrictMetricProfileStatus.PUBLISHED or next_ == StrictMetricProfileStatus.RETIRED
            case StrictMetricProfileStatus.PUBLISHED:
                match next_:
                    case StrictMetricProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMetricProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> StrictMetricProfile:
        return StrictMetricProfile(
            code=self.code,
            name=self.name,
            title=self.title,
            label=self.label,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_metric_profile(code: str, name: str) -> StrictMetricProfile:
    """Starts a strict metric profile in status created."""
    return StrictMetricProfile(
        code=code,
        name=name,
        title="",
        label="",
        budget=0.0,
        status=StrictMetricProfileStatus.CREATED,
    )


class StrictMetricProfileRule(Protocol):
    """A rule a strict metric profile must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricProfile) -> list[str]: ...


@dataclass
class StrictMetricProfileLabelLengthRule:
    max_length: int

    def check(self, item: StrictMetricProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricProfileTitleLengthRule:
    max_length: int

    def check(self, item: StrictMetricProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricProfileAllowedNameRule:
    allowed: list[str]

    def check(self, item: StrictMetricProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class StrictMetricProfileRequiredNameRule:
    message: str

    def check(self, item: StrictMetricProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMetricProfileValidator:
    """Runs every rule of a strict metric profile."""

    rules: list[StrictMetricProfileRule]

    def validate(self, item: StrictMetricProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMetricProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_profile_validator() -> StrictMetricProfileValidator:
    return StrictMetricProfileValidator(
        rules=[StrictMetricProfileLabelLengthRule(max_length=255), StrictMetricProfileTitleLengthRule(max_length=255), StrictMetricProfileAllowedNameRule(allowed=[]), StrictMetricProfileRequiredNameRule(message="strict metric profile needs a value")],
    )


class StrictMetricProfileStore(Protocol):
    """Keeps strict metric profiles by code."""

    def find(self, code: str) -> StrictMetricProfile | None: ...

    def save(self, item: StrictMetricProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricProfile]: ...


@dataclass
class MemoryStrictMetricProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricProfile]
    order: list[str]

    def find(self, code: str) -> StrictMetricProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricProfile) -> None:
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

    def list(self) -> list[StrictMetricProfile]:
        out: list[StrictMetricProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_profile_store() -> StrictMetricProfileStore:
    return MemoryStrictMetricProfileStore(items={}, order=[])


@dataclass
class CachedStrictMetricProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricProfileStore
    entries: dict[str, StrictMetricProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricProfile]:
        return self.inner.list()


def new_cached_strict_metric_profile_store(
    inner: MemoryStrictMetricProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricProfileStore:
    return CachedStrictMetricProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMetricProfileQuery:
    """Selects strict metric profiles. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricProfile) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricProfile]) -> list[StrictMetricProfile]:
        matched: list[StrictMetricProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_profiles(
    store: StrictMetricProfileStore,
    query: StrictMetricProfileQuery,
) -> list[StrictMetricProfile]:
    return query.apply(store.list())


class StrictMetricProfileAdjuster(Protocol):
    """One step of the strict metric profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMetricProfile, value: float) -> float: ...


@dataclass
class NameStrictMetricProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictMetricProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictMetricProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMetricProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictMetricProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictMetricProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictMetricProfileEngine:
    """Runs the strict metric profile steps in order and keeps a trace of each."""

    steps: list[StrictMetricProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictMetricProfile) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictMetricProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_metric_profile_engine() -> StrictMetricProfileEngine:
    return StrictMetricProfileEngine(
        steps=[NameStrictMetricProfileAdjuster(factors={"south": 0.73, "retail": 1.14}), PercentStrictMetricProfileAdjuster(percent=8.2), CapStrictMetricProfileAdjuster(cap=47180.0)],
        trace=[],
        floor=0.1,
        ceiling=67715.8,
    )


@dataclass
class StrictMetricProfileView:
    """How screens and exports show a strict metric profile."""

    code: str
    name: str
    title: str
    label: str
    budget: str
    status_label: str


def to_strict_metric_profile_view(item: StrictMetricProfile) -> StrictMetricProfileView:
    return StrictMetricProfileView(
        code=truncate(item.code, 80),
        name=item.name,
        title=truncate(item.title, 64),
        label=truncate(item.label, 120),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_metric_profile_views(items: list[StrictMetricProfile]) -> list[StrictMetricProfileView]:
    views: list[StrictMetricProfileView] = []
    for item in items:
        views.append(to_strict_metric_profile_view(item))
    return views


def sum_strict_metric_profile_view(view: StrictMetricProfileView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


def strict_metric_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_metric_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def strict_metric_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64625.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64625.0:
            break
        spent += amount
        accepted += 1
    return accepted
