"""Profile cycles: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.template.quarantine_entry import classify_quarantine_entry
from acme_data.domains.quality.quarantine.template.quarantine_policy import QuarantinePolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfileCycleStatus(StrEnum):
    """Where a profile cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ProfileCycle:
    """One profile cycle, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    model_id: str
    discount: float
    ends_at: int
    accuracy: float
    summary: str
    pinned: bool
    quantity: int
    status: ProfileCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ProfileCycleStatus) -> bool:
        match self.status:
            case ProfileCycleStatus.IDLE:
                return next_ == ProfileCycleStatus.READY or next_ == ProfileCycleStatus.STOPPED
            case ProfileCycleStatus.WARMING:
                match next_:
                    case ProfileCycleStatus.STOPPED:
                        return True
                return False
            case ProfileCycleStatus.READY:
                match next_:
                    case ProfileCycleStatus.STOPPED:
                        return True
                return False
            case ProfileCycleStatus.DRAINING:
                match next_:
                    case ProfileCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.accuracy + self.discount, 2)

    def copy(self) -> ProfileCycle:
        return ProfileCycle(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            model_id=self.model_id,
            discount=self.discount,
            ends_at=self.ends_at,
            accuracy=self.accuracy,
            summary=self.summary,
            pinned=self.pinned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_cycle(code: str, title: str) -> ProfileCycle:
    """Starts a profile cycle in status idle."""
    return ProfileCycle(
        code=code,
        title=title,
        threshold=0.0,
        model_id="",
        discount=0.0,
        ends_at=0,
        accuracy=0.0,
        summary="",
        pinned=False,
        quantity=0,
        status=ProfileCycleStatus.IDLE,
    )


class ProfileCycleRule(Protocol):
    """A rule a profile cycle must pass. Check returns its problems, or none."""

    def check(self, item: ProfileCycle) -> list[str]: ...


@dataclass
class ProfileCycleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ProfileCycle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileCycleTitleLengthRule:
    max_length: int

    def check(self, item: ProfileCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileCycleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ProfileCycle) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ProfileCycleRequiredSummaryRule:
    message: str

    def check(self, item: ProfileCycle) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileCycleValidator:
    """Runs every rule of a profile cycle."""

    rules: list[ProfileCycleRule]

    def validate(self, item: ProfileCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_cycle_validator() -> ProfileCycleValidator:
    return ProfileCycleValidator(
        rules=[ProfileCycleThresholdRangeRule(min=5.3, max=1913.4), ProfileCycleTitleLengthRule(max_length=16), ProfileCycleDiscountRangeRule(min=9.4, max=2407.1), ProfileCycleRequiredSummaryRule(message="profile cycle needs a value")],
    )


class ProfileCycleStore(Protocol):
    """Keeps profile cycles by code."""

    def find(self, code: str) -> ProfileCycle | None: ...

    def save(self, item: ProfileCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileCycle]: ...


@dataclass
class MemoryProfileCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileCycle]
    order: list[str]

    def find(self, code: str) -> ProfileCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileCycle) -> None:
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

    def list(self) -> list[ProfileCycle]:
        out: list[ProfileCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_cycle_store() -> ProfileCycleStore:
    return MemoryProfileCycleStore(items={}, order=[])


@dataclass
class CachedProfileCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileCycleStore
    entries: dict[str, ProfileCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileCycle]:
        return self.inner.list()


def new_cached_profile_cycle_store(inner: MemoryProfileCycleStore, ttl: int, clock: Clock) -> ProfileCycleStore:
    return CachedProfileCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileCycleQuery:
    """Selects profile cycles. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileCycle]) -> list[ProfileCycle]:
        matched: list[ProfileCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_cycles(store: ProfileCycleStore, query: ProfileCycleQuery) -> list[ProfileCycle]:
    return query.apply(store.list())


@dataclass
class ProfileCycleView:
    """How screens and exports show a profile cycle."""

    code_text: str
    title_text: str
    threshold: str
    model_id: str
    discount: str
    ends_at_text: str
    accuracy: str
    summary: str
    pinned: str
    quantity_text: str
    status_label: str


def to_profile_cycle_view(item: ProfileCycle) -> ProfileCycleView:
    return ProfileCycleView(
        code_text=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        model_id=truncate(item.model_id, 80),
        discount=format(item.discount, ".2f"),
        ends_at_text=str(item.ends_at),
        accuracy=format(item.accuracy, ".2f"),
        summary=item.summary,
        pinned=f"{item.pinned}",
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_profile_cycle_views(items: list[ProfileCycle]) -> list[ProfileCycleView]:
    views: list[ProfileCycleView] = []
    for item in items:
        views.append(to_profile_cycle_view(item))
    return views


def sum_profile_cycle_view(view: ProfileCycleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_discount = float(view.discount)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_threshold + parsed_discount + float(parsed_ends_at)


def profile_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def profile_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76328.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76328.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_profile_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_profile_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_quarantine_policies_for_cycle(items: list[QuarantinePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_profile_cycles_from_policy(items: list[QuarantinePolicy]) -> list[ProfileCycle]:
    out: list[ProfileCycle] = []
    for item in items:
        derived = new_profile_cycle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_profile_cycle(item: ProfileCycle) -> str:
    return classify_quarantine_entry(item.adjusted_load())
