"""Tiered guardrail preferences: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.legacy_metric_exception.strict_metric_milestone import (
    StrictMetricMilestone,
    strict_metric_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredGuardrailPreferenceStatus(StrEnum):
    """Where a tiered guardrail preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredGuardrailPreference:
    """One tiered guardrail preference, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    pinned: bool
    ceiling: float
    floor_value: float
    status: TieredGuardrailPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailPreferenceStatus) -> bool:
        match self.status:
            case TieredGuardrailPreferenceStatus.NEW:
                match next_:
                    case TieredGuardrailPreferenceStatus.QUEUED:
                        return True
                return False
            case TieredGuardrailPreferenceStatus.QUEUED:
                return next_ == TieredGuardrailPreferenceStatus.FAILED
            case TieredGuardrailPreferenceStatus.RUNNING:
                match next_:
                    case TieredGuardrailPreferenceStatus.FAILED:
                        return True
                return False
            case TieredGuardrailPreferenceStatus.DONE:
                return next_ == TieredGuardrailPreferenceStatus.FAILED
        return False

    def move_to(self, next_: TieredGuardrailPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_load(self) -> float:
        return round(self.ceiling - self.floor_value, 2)

    def copy(self) -> TieredGuardrailPreference:
        return TieredGuardrailPreference(
            code=self.code,
            title=self.title,
            locale=self.locale,
            pinned=self.pinned,
            ceiling=self.ceiling,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_guardrail_preference(code: str, title: str) -> TieredGuardrailPreference:
    """Starts a tiered guardrail preference in status new."""
    return TieredGuardrailPreference(
        code=code,
        title=title,
        locale="",
        pinned=False,
        ceiling=0.0,
        floor_value=0.0,
        status=TieredGuardrailPreferenceStatus.NEW,
    )


class TieredGuardrailPreferenceRule(Protocol):
    """A rule a tiered guardrail preference must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailPreference) -> list[str]: ...


@dataclass
class TieredGuardrailPreferenceCeilingRangeRule:
    min: float
    max: float

    def check(self, item: TieredGuardrailPreference) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredGuardrailPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: TieredGuardrailPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredGuardrailPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailPreferenceValidator:
    """Runs every rule of a tiered guardrail preference."""

    rules: list[TieredGuardrailPreferenceRule]

    def validate(self, item: TieredGuardrailPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGuardrailPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_preference_validator() -> TieredGuardrailPreferenceValidator:
    return TieredGuardrailPreferenceValidator(
        rules=[TieredGuardrailPreferenceCeilingRangeRule(min=4.5, max=4429.6), TieredGuardrailPreferenceCodePrefixRule(prefix="Q"), TieredGuardrailPreferenceCodeLengthRule(max_length=64)],
    )


class TieredGuardrailPreferenceStore(Protocol):
    """Keeps tiered guardrail preferences by code."""

    def find(self, code: str) -> TieredGuardrailPreference | None: ...

    def save(self, item: TieredGuardrailPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailPreference]: ...


@dataclass
class MemoryTieredGuardrailPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailPreference]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailPreference) -> None:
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

    def list(self) -> list[TieredGuardrailPreference]:
        out: list[TieredGuardrailPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_preference_store() -> TieredGuardrailPreferenceStore:
    return MemoryTieredGuardrailPreferenceStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailPreferenceStore
    entries: dict[str, TieredGuardrailPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailPreference]:
        return self.inner.list()


def new_cached_tiered_guardrail_preference_store(
    inner: MemoryTieredGuardrailPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailPreferenceStore:
    return CachedTieredGuardrailPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailPreferenceQuery:
    """Selects tiered guardrail preferences. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailPreference]) -> list[TieredGuardrailPreference]:
        matched: list[TieredGuardrailPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_preferences(
    store: TieredGuardrailPreferenceStore,
    query: TieredGuardrailPreferenceQuery,
) -> list[TieredGuardrailPreference]:
    return query.apply(store.list())


class TieredGuardrailPreferenceModifier(Protocol):
    """One step of the tiered guardrail preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float: ...


@dataclass
class RoundingTieredGuardrailPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredGuardrailPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredGuardrailPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleTieredGuardrailPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredGuardrailPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredGuardrailPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredGuardrailPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredGuardrailPreferenceEngine:
    """Runs the tiered guardrail preference steps in order and keeps a trace of each."""

    steps: list[TieredGuardrailPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredGuardrailPreference) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredGuardrailPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_guardrail_preference_engine() -> TieredGuardrailPreferenceEngine:
    return TieredGuardrailPreferenceEngine(
        steps=[RoundingTieredGuardrailPreferenceAdjuster(step=0.1), CapTieredGuardrailPreferenceAdjuster(cap=7919.0), PercentTieredGuardrailPreferenceAdjuster(percent=-16.5), LocaleTieredGuardrailPreferenceAdjuster(factors={"north": 0.76}), MinimumTieredGuardrailPreferenceAdjuster(minimum=39.1), TieredTieredGuardrailPreferenceAdjuster(bounds=[6939.0, 7281.0, 8405.0], rates=[0.98, 0.81, 0.91])],
        trace=[],
        floor=1.4,
        ceiling=23982.9,
    )


def tiered_guardrail_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def tiered_guardrail_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_guardrail_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68677.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68677.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_guardrail_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-guardrail-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_metric_milestones_for_preference(items: list[StrictMetricMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_tiered_guardrail_preferences_from_milestone(
    items: list[StrictMetricMilestone],
) -> list[TieredGuardrailPreference]:
    out: list[TieredGuardrailPreference] = []
    for item in items:
        derived = new_tiered_guardrail_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_tiered_guardrail_preference(item: TieredGuardrailPreference) -> str:
    return strict_metric_milestone_bucket(item.net_load())
