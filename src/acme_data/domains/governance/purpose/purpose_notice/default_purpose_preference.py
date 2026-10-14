"""Default purpose preferences: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.slot.batched_retention_slot import BatchedRetentionSlot
from acme_data.domains.governance.retention.slot.lenient_retention_proposal import (
    normalize_lenient_retention_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultPurposePreferenceStatus(StrEnum):
    """Where a default purpose preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultPurposePreference:
    """The record of a default purpose preference and its current status."""

    code: str
    title: str
    floor_value: float
    budget: float
    capacity: int
    priority: int
    status: DefaultPurposePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPurposePreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultPurposePreferenceStatus) -> bool:
        match self.status:
            case DefaultPurposePreferenceStatus.OPEN:
                match next_:
                    case DefaultPurposePreferenceStatus.IN_REVIEW:
                        return True
                return False
            case DefaultPurposePreferenceStatus.IN_REVIEW:
                match next_:
                    case DefaultPurposePreferenceStatus.REOPENED:
                        return True
                return False
            case DefaultPurposePreferenceStatus.RESOLVED:
                match next_:
                    case DefaultPurposePreferenceStatus.REOPENED | DefaultPurposePreferenceStatus.ARCHIVED:
                        return True
                return False
            case DefaultPurposePreferenceStatus.REOPENED:
                return next_ == DefaultPurposePreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultPurposePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default purpose preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default purpose preference'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.capacity) + self.floor_value, 2)

    def copy(self) -> DefaultPurposePreference:
        return DefaultPurposePreference(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            budget=self.budget,
            capacity=self.capacity,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_purpose_preference(code: str, title: str) -> DefaultPurposePreference:
    """Starts a default purpose preference in status open."""
    return DefaultPurposePreference(
        code=code,
        title=title,
        floor_value=0.0,
        budget=0.0,
        capacity=0,
        priority=0,
        status=DefaultPurposePreferenceStatus.OPEN,
    )


class DefaultPurposePreferenceRule(Protocol):
    """A rule a default purpose preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPurposePreference) -> list[str]: ...


@dataclass
class DefaultPurposePreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultPurposePreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DefaultPurposePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: DefaultPurposePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultPurposePreferenceRequiredCodeRule:
    message: str

    def check(self, item: DefaultPurposePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPurposePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposePreferenceRequiredTitleRule:
    message: str

    def check(self, item: DefaultPurposePreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposePreferenceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultPurposePreference) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposePreferenceValidator:
    """Runs every rule of a default purpose preference."""

    rules: list[DefaultPurposePreferenceRule]

    def validate(self, item: DefaultPurposePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultPurposePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPurposePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_purpose_preference_validator() -> DefaultPurposePreferenceValidator:
    return DefaultPurposePreferenceValidator(
        rules=[DefaultPurposePreferenceAllowedCodeRule(allowed=["adaptive"]), DefaultPurposePreferenceCodePrefixRule(prefix="X"), DefaultPurposePreferenceRequiredCodeRule(message="default purpose preference needs an entry"), DefaultPurposePreferenceCodeLengthRule(max_length=1000), DefaultPurposePreferenceRequiredTitleRule(message="default purpose preference needs a value"), DefaultPurposePreferenceCapacityRangeRule(min=32, max=3600)],
    )


class DefaultPurposePreferenceStore(Protocol):
    """Keeps default purpose preferences by code."""

    def find(self, code: str) -> DefaultPurposePreference | None: ...

    def save(self, item: DefaultPurposePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPurposePreference]: ...


@dataclass
class MemoryDefaultPurposePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPurposePreference]
    order: list[str]

    def find(self, code: str) -> DefaultPurposePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPurposePreference) -> None:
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

    def list(self) -> list[DefaultPurposePreference]:
        out: list[DefaultPurposePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_purpose_preference_store() -> DefaultPurposePreferenceStore:
    return MemoryDefaultPurposePreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultPurposePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPurposePreferenceStore
    entries: dict[str, DefaultPurposePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPurposePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPurposePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPurposePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPurposePreference]:
        return self.inner.list()


def new_cached_default_purpose_preference_store(
    inner: MemoryDefaultPurposePreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultPurposePreferenceStore:
    return CachedDefaultPurposePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPurposePreferenceQuery:
    """Selects default purpose preferences. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPurposePreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPurposePreference]) -> list[DefaultPurposePreference]:
        matched: list[DefaultPurposePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_purpose_preferences(
    store: DefaultPurposePreferenceStore,
    query: DefaultPurposePreferenceQuery,
) -> list[DefaultPurposePreference]:
    return query.apply(store.list())


class DefaultPurposePreferenceFactor(Protocol):
    """One step of the default purpose preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPurposePreference, value: float) -> float: ...


@dataclass
class FlaggedDefaultPurposePreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultPurposePreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultPurposePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultPurposePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultPurposePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultPurposePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultPurposePreferenceEngine:
    """Runs the default purpose preference steps in order and keeps a trace of each."""

    steps: list[DefaultPurposePreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultPurposePreference) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultPurposePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_purpose_preference_engine(flags: Registry) -> DefaultPurposePreferenceEngine:
    return DefaultPurposePreferenceEngine(
        steps=[FlaggedDefaultPurposePreferenceAdjuster(flags=flags, flag="default-purpose-preference-manual", percent=-0.6), PercentDefaultPurposePreferenceAdjuster(percent=9.2), CapDefaultPurposePreferenceAdjuster(cap=49736.0)],
        trace=[],
        floor=3.1,
        ceiling=83813.5,
    )


@dataclass
class DefaultPurposePreferenceView:
    """How screens and exports show a default purpose preference."""

    code: str
    title: str
    floor_value: str
    budget_text: str
    capacity: str
    priority_text: str
    status_label: str


def to_default_purpose_preference_view(item: DefaultPurposePreference) -> DefaultPurposePreferenceView:
    return DefaultPurposePreferenceView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 80),
        floor_value=format(item.floor_value, ".2f"),
        budget_text=format(item.budget, ".2f"),
        capacity=str(item.capacity),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_default_purpose_preference_views(
    items: list[DefaultPurposePreference],
) -> list[DefaultPurposePreferenceView]:
    views: list[DefaultPurposePreferenceView] = []
    for item in items:
        views.append(to_default_purpose_preference_view(item))
    return views


def sum_default_purpose_preference_view(view: DefaultPurposePreferenceView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_budget = float(view.budget_text)
    parsed_capacity = int(view.capacity)
    return parsed_floor_value + parsed_budget + float(parsed_capacity)


@dataclass
class DefaultPurposePreferenceDesk:
    """Moves default purpose preferences through their life cycle and keeps a journal of what it did."""

    store: DefaultPurposePreferenceStore
    validator: DefaultPurposePreferenceValidator
    clock: Clock
    journal: list[str]
    engine: DefaultPurposePreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default purpose preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultPurposePreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default purpose preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultPurposePreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default purpose preference {code} not found")
        result = self.engine.compute(item)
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


def new_default_purpose_preference_desk(
    store: DefaultPurposePreferenceStore,
    clock: Clock,
    flags: Registry,
) -> DefaultPurposePreferenceDesk:
    return DefaultPurposePreferenceDesk(
        store=store,
        validator=default_default_purpose_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_default_purpose_preference_engine(flags),
    )


def probe_default_purpose_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-purpose-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_purpose_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_retention_slots_for_preference(items: list[BatchedRetentionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_purpose_preferences_from_slot(
    items: list[BatchedRetentionSlot],
) -> list[DefaultPurposePreference]:
    out: list[DefaultPurposePreference] = []
    for item in items:
        derived = new_default_purpose_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_default_purpose_preference(item: DefaultPurposePreference) -> str:
    return normalize_lenient_retention_proposal_code(item.code)
