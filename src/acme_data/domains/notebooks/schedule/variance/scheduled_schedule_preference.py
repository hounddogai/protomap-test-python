"""Scheduled schedule preferences: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.request.fallback_schedule_draft import FallbackScheduleDraft
from acme_data.domains.notebooks.schedule.request.rolling_schedule_forecast import rolling_schedule_forecast_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledSchedulePreferenceStatus(StrEnum):
    """Where a scheduled schedule preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledSchedulePreference:
    """The record of a scheduled schedule preference and its current status."""

    code: str
    name: str
    updated_at: int
    unit: str
    null_ratio: float
    country: str
    ends_at: int
    partition: str
    amount: float
    cost: float
    status: ScheduledSchedulePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSchedulePreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSchedulePreferenceStatus) -> bool:
        match self.status:
            case ScheduledSchedulePreferenceStatus.IDLE:
                return next_ == ScheduledSchedulePreferenceStatus.DRAINING or next_ == ScheduledSchedulePreferenceStatus.STOPPED
            case ScheduledSchedulePreferenceStatus.WARMING:
                return next_ == ScheduledSchedulePreferenceStatus.STOPPED
            case ScheduledSchedulePreferenceStatus.READY:
                return next_ == ScheduledSchedulePreferenceStatus.DRAINING
            case ScheduledSchedulePreferenceStatus.DRAINING:
                match next_:
                    case ScheduledSchedulePreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSchedulePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled schedule preference'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) * float(self.ends_at), 2)

    def copy(self) -> ScheduledSchedulePreference:
        return ScheduledSchedulePreference(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            unit=self.unit,
            null_ratio=self.null_ratio,
            country=self.country,
            ends_at=self.ends_at,
            partition=self.partition,
            amount=self.amount,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_schedule_preference(code: str, name: str) -> ScheduledSchedulePreference:
    """Starts a scheduled schedule preference in status idle."""
    return ScheduledSchedulePreference(
        code=code,
        name=name,
        updated_at=0,
        unit="",
        null_ratio=0.0,
        country="",
        ends_at=0,
        partition="",
        amount=0.0,
        cost=0.0,
        status=ScheduledSchedulePreferenceStatus.IDLE,
    )


class ScheduledSchedulePreferenceRule(Protocol):
    """A rule a scheduled schedule preference must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSchedulePreference) -> list[str]: ...


@dataclass
class ScheduledSchedulePreferenceCountryLengthRule:
    max_length: int

    def check(self, item: ScheduledSchedulePreference) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSchedulePreferenceRequiredCountryRule:
    message: str

    def check(self, item: ScheduledSchedulePreference) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSchedulePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledSchedulePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledSchedulePreferenceUnitLengthRule:
    max_length: int

    def check(self, item: ScheduledSchedulePreference) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSchedulePreferenceRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSchedulePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSchedulePreferenceRequiredNameRule:
    message: str

    def check(self, item: ScheduledSchedulePreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSchedulePreferenceValidator:
    """Runs every rule of a scheduled schedule preference."""

    rules: list[ScheduledSchedulePreferenceRule]

    def validate(self, item: ScheduledSchedulePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSchedulePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSchedulePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_preference_validator() -> ScheduledSchedulePreferenceValidator:
    return ScheduledSchedulePreferenceValidator(
        rules=[ScheduledSchedulePreferenceCountryLengthRule(max_length=120), ScheduledSchedulePreferenceRequiredCountryRule(message="scheduled schedule preference needs an entry"), ScheduledSchedulePreferenceCodePrefixRule(prefix="X"), ScheduledSchedulePreferenceUnitLengthRule(max_length=120), ScheduledSchedulePreferenceRequiredCodeRule(message="scheduled schedule preference needs this field"), ScheduledSchedulePreferenceRequiredNameRule(message="scheduled schedule preference needs this field")],
    )


class ScheduledSchedulePreferenceStore(Protocol):
    """Keeps scheduled schedule preferences by code."""

    def find(self, code: str) -> ScheduledSchedulePreference | None: ...

    def save(self, item: ScheduledSchedulePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSchedulePreference]: ...


@dataclass
class MemoryScheduledSchedulePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSchedulePreference]
    order: list[str]

    def find(self, code: str) -> ScheduledSchedulePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSchedulePreference) -> None:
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

    def list(self) -> list[ScheduledSchedulePreference]:
        out: list[ScheduledSchedulePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_preference_store() -> ScheduledSchedulePreferenceStore:
    return MemoryScheduledSchedulePreferenceStore(items={}, order=[])


@dataclass
class CachedScheduledSchedulePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSchedulePreferenceStore
    entries: dict[str, ScheduledSchedulePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSchedulePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSchedulePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSchedulePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSchedulePreference]:
        return self.inner.list()


def new_cached_scheduled_schedule_preference_store(
    inner: MemoryScheduledSchedulePreferenceStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSchedulePreferenceStore:
    return CachedScheduledSchedulePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSchedulePreferenceQuery:
    """Selects scheduled schedule preferences. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSchedulePreference) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSchedulePreference]) -> list[ScheduledSchedulePreference]:
        matched: list[ScheduledSchedulePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_preferences(
    store: ScheduledSchedulePreferenceStore,
    query: ScheduledSchedulePreferenceQuery,
) -> list[ScheduledSchedulePreference]:
    return query.apply(store.list())


class ScheduledSchedulePreferenceAdjuster(Protocol):
    """One step of the scheduled schedule preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSchedulePreference, value: float) -> float: ...


@dataclass
class RoundingScheduledSchedulePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSchedulePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduledSchedulePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSchedulePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledSchedulePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSchedulePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledSchedulePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSchedulePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledSchedulePreferenceEngine:
    """Runs the scheduled schedule preference steps in order and keeps a trace of each."""

    steps: list[ScheduledSchedulePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledSchedulePreference) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ScheduledSchedulePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_schedule_preference_engine() -> ScheduledSchedulePreferenceEngine:
    return ScheduledSchedulePreferenceEngine(
        steps=[RoundingScheduledSchedulePreferenceAdjuster(step=0.5), PercentScheduledSchedulePreferenceAdjuster(percent=-13.9), MinimumScheduledSchedulePreferenceAdjuster(minimum=2.6), CapScheduledSchedulePreferenceAdjuster(cap=2575.0)],
        trace=[],
        floor=1.4,
        ceiling=81675.6,
    )


@dataclass
class ScheduledSchedulePreferenceView:
    """How screens and exports show a scheduled schedule preference."""

    code: str
    name: str
    updated_at: str
    unit: str
    null_ratio_text: str
    country: str
    ends_at: str
    partition: str
    amount_text: str
    cost: str
    status_label: str


def to_scheduled_schedule_preference_view(item: ScheduledSchedulePreference) -> ScheduledSchedulePreferenceView:
    return ScheduledSchedulePreferenceView(
        code=item.code,
        name=item.name,
        updated_at=str(item.updated_at),
        unit=truncate(item.unit, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        country=truncate(item.country, 80),
        ends_at=str(item.ends_at),
        partition=item.partition,
        amount_text=format(item.amount, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schedule_preference_views(
    items: list[ScheduledSchedulePreference],
) -> list[ScheduledSchedulePreferenceView]:
    views: list[ScheduledSchedulePreferenceView] = []
    for item in items:
        views.append(to_scheduled_schedule_preference_view(item))
    return views


def sum_scheduled_schedule_preference_view(view: ScheduledSchedulePreferenceView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_updated_at) + parsed_null_ratio + float(parsed_ends_at)


@dataclass
class ScheduledSchedulePreferenceCoordinator:
    """Moves scheduled schedule preferences through their life cycle and keeps a journal of what it did."""

    store: ScheduledSchedulePreferenceStore
    validator: ScheduledSchedulePreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSchedulePreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSchedulePreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSchedulePreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schedule preference {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_schedule_preference_coordinator(
    store: ScheduledSchedulePreferenceStore,
    clock: Clock,
) -> ScheduledSchedulePreferenceCoordinator:
    return ScheduledSchedulePreferenceCoordinator(
        store=store,
        validator=default_scheduled_schedule_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_schedule_preference_engine(),
    )


def probe_scheduled_schedule_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-schedule-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_schedule_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_fallback_schedule_drafts_for_preference(items: list[FallbackScheduleDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_schedule_preferences_from_draft(
    items: list[FallbackScheduleDraft],
) -> list[ScheduledSchedulePreference]:
    out: list[ScheduledSchedulePreference] = []
    for item in items:
        derived = new_scheduled_schedule_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_scheduled_schedule_preference(item: ScheduledSchedulePreference) -> str:
    return rolling_schedule_forecast_bucket(item.net_volume())
