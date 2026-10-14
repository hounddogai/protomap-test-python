"""Scheduled query cost profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledQueryCostProfileStatus(StrEnum):
    """Where a scheduled query cost profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledQueryCostProfile:
    """A scheduled query cost profile. Its code is unique within a tenant."""

    code: str
    title: str
    minimum: float
    category: str
    discount: float
    status: ScheduledQueryCostProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryCostProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryCostProfileStatus) -> bool:
        match self.status:
            case ScheduledQueryCostProfileStatus.PROPOSED:
                return next_ == ScheduledQueryCostProfileStatus.APPROVED or next_ == ScheduledQueryCostProfileStatus.REJECTED
            case ScheduledQueryCostProfileStatus.APPROVED:
                return next_ == ScheduledQueryCostProfileStatus.REJECTED or next_ == ScheduledQueryCostProfileStatus.WITHDRAWN
            case ScheduledQueryCostProfileStatus.REJECTED:
                match next_:
                    case ScheduledQueryCostProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQueryCostProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query cost profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled query cost profile'} {self.code}"

    def projected_total(self) -> float:
        return round(self.discount - self.minimum, 2)

    def copy(self) -> ScheduledQueryCostProfile:
        return ScheduledQueryCostProfile(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            category=self.category,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_query_cost_profile(code: str, title: str) -> ScheduledQueryCostProfile:
    """Starts a scheduled query cost profile in status proposed."""
    return ScheduledQueryCostProfile(
        code=code,
        title=title,
        minimum=0.0,
        category="",
        discount=0.0,
        status=ScheduledQueryCostProfileStatus.PROPOSED,
    )


class ScheduledQueryCostProfileRule(Protocol):
    """A rule a scheduled query cost profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryCostProfile) -> list[str]: ...


@dataclass
class ScheduledQueryCostProfileMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryCostProfile) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryCostProfileCategoryLengthRule:
    max_length: int

    def check(self, item: ScheduledQueryCostProfile) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQueryCostProfileDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryCostProfile) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQueryCostProfileRequiredTitleRule:
    message: str

    def check(self, item: ScheduledQueryCostProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryCostProfileValidator:
    """Runs every rule of a scheduled query cost profile."""

    rules: list[ScheduledQueryCostProfileRule]

    def validate(self, item: ScheduledQueryCostProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQueryCostProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryCostProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_cost_profile_validator() -> ScheduledQueryCostProfileValidator:
    return ScheduledQueryCostProfileValidator(
        rules=[ScheduledQueryCostProfileMinimumRangeRule(min=9.2, max=1880.6), ScheduledQueryCostProfileCategoryLengthRule(max_length=16), ScheduledQueryCostProfileDiscountRangeRule(min=6.4, max=1244.1), ScheduledQueryCostProfileRequiredTitleRule(message="scheduled query cost profile needs a value")],
    )


class ScheduledQueryCostProfileStore(Protocol):
    """Keeps scheduled query cost profiles by code."""

    def find(self, code: str) -> ScheduledQueryCostProfile | None: ...

    def save(self, item: ScheduledQueryCostProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryCostProfile]: ...


@dataclass
class MemoryScheduledQueryCostProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryCostProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryCostProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryCostProfile) -> None:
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

    def list(self) -> list[ScheduledQueryCostProfile]:
        out: list[ScheduledQueryCostProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_cost_profile_store() -> ScheduledQueryCostProfileStore:
    return MemoryScheduledQueryCostProfileStore(items={}, order=[])


@dataclass
class CachedScheduledQueryCostProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryCostProfileStore
    entries: dict[str, ScheduledQueryCostProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryCostProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryCostProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryCostProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryCostProfile]:
        return self.inner.list()


def new_cached_scheduled_query_cost_profile_store(
    inner: MemoryScheduledQueryCostProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryCostProfileStore:
    return CachedScheduledQueryCostProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryCostProfileQuery:
    """Selects scheduled query cost profiles. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryCostProfile) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryCostProfile]) -> list[ScheduledQueryCostProfile]:
        matched: list[ScheduledQueryCostProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_cost_profiles(
    store: ScheduledQueryCostProfileStore,
    query: ScheduledQueryCostProfileQuery,
) -> list[ScheduledQueryCostProfile]:
    return query.apply(store.list())


class ScheduledQueryCostProfileAdjuster(Protocol):
    """One step of the scheduled query cost profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQueryCostProfile, value: float) -> float: ...


@dataclass
class ScheduledQueryCostProfileMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: ScheduledQueryCostProfile, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class FlaggedScheduledQueryCostProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQueryCostProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledQueryCostProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledQueryCostProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledQueryCostProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledQueryCostProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledQueryCostProfileEngine:
    """Runs the scheduled query cost profile steps in order and keeps a trace of each."""

    steps: list[ScheduledQueryCostProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledQueryCostProfile) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ScheduledQueryCostProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_query_cost_profile_engine(flags: Registry) -> ScheduledQueryCostProfileEngine:
    return ScheduledQueryCostProfileEngine(
        steps=[ScheduledQueryCostProfileMinimumOffsetAdjuster(weight=1.13), FlaggedScheduledQueryCostProfileAdjuster(flags=flags, flag="scheduled-query-cost-profile-manual", percent=-3.0), CapScheduledQueryCostProfileAdjuster(cap=45674.0), PercentScheduledQueryCostProfileAdjuster(percent=0.1)],
        trace=[],
        floor=2.3,
        ceiling=82068.3,
    )


@dataclass
class ScheduledQueryCostProfileView:
    """How screens and exports show a scheduled query cost profile."""

    code: str
    title: str
    minimum_text: str
    category: str
    discount: str
    status_label: str


def to_scheduled_query_cost_profile_view(item: ScheduledQueryCostProfile) -> ScheduledQueryCostProfileView:
    return ScheduledQueryCostProfileView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 40),
        minimum_text=format(item.minimum, ".2f"),
        category=item.category,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_query_cost_profile_views(
    items: list[ScheduledQueryCostProfile],
) -> list[ScheduledQueryCostProfileView]:
    views: list[ScheduledQueryCostProfileView] = []
    for item in items:
        views.append(to_scheduled_query_cost_profile_view(item))
    return views


def sum_scheduled_query_cost_profile_view(view: ScheduledQueryCostProfileView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_discount = float(view.discount)
    return parsed_minimum + parsed_discount


@dataclass
class ScheduledQueryCostProfileCoordinator:
    """Moves scheduled query cost profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduledQueryCostProfileStore
    validator: ScheduledQueryCostProfileValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledQueryCostProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query cost profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQueryCostProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query cost profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQueryCostProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled query cost profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_query_cost_profile_coordinator(
    store: ScheduledQueryCostProfileStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledQueryCostProfileCoordinator:
    return ScheduledQueryCostProfileCoordinator(
        store=store,
        validator=default_scheduled_query_cost_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_query_cost_profile_engine(flags),
    )


def classify_scheduled_query_cost_profile(score: float) -> str:
    """Names the band a scheduled query cost profile score falls in."""
    if score < 14.3:
        return "medium"
    if score < 45.3:
        return "low"
    return "elevated"


def probe_scheduled_query_cost_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-query-cost-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_query_cost_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
