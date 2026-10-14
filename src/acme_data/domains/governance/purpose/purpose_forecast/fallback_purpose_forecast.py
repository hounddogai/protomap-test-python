"""Fallback purpose forecasts: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_cycle.default_masking_rule_snapshot import (
    DefaultMaskingRuleSnapshot,
)
from acme_data.domains.governance.masking_rule.rule_cycle.tiered_masking_rule_cycle import (
    tiered_masking_rule_cycle_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackPurposeForecastStatus(StrEnum):
    """Where a fallback purpose forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackPurposeForecast:
    """The record of a fallback purpose forecast and its current status."""

    code: str
    name: str
    active: bool
    label: str
    updated_at: int
    status: FallbackPurposeForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackPurposeForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackPurposeForecastStatus) -> bool:
        match self.status:
            case FallbackPurposeForecastStatus.REQUESTED:
                match next_:
                    case FallbackPurposeForecastStatus.GRANTED:
                        return True
                return False
            case FallbackPurposeForecastStatus.GRANTED:
                match next_:
                    case FallbackPurposeForecastStatus.REVOKED | FallbackPurposeForecastStatus.EXPIRED:
                        return True
                return False
            case FallbackPurposeForecastStatus.REVOKED:
                return next_ == FallbackPurposeForecastStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackPurposeForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback purpose forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> FallbackPurposeForecast:
        return FallbackPurposeForecast(
            code=self.code,
            name=self.name,
            active=self.active,
            label=self.label,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_purpose_forecast(code: str, name: str) -> FallbackPurposeForecast:
    """Starts a fallback purpose forecast in status requested."""
    return FallbackPurposeForecast(
        code=code,
        name=name,
        active=False,
        label="",
        updated_at=0,
        status=FallbackPurposeForecastStatus.REQUESTED,
    )


class FallbackPurposeForecastRule(Protocol):
    """A rule a fallback purpose forecast must pass. Check returns its problems, or none."""

    def check(self, item: FallbackPurposeForecast) -> list[str]: ...


@dataclass
class FallbackPurposeForecastActiveGuardRule:
    limit: int

    def check(self, item: FallbackPurposeForecast) -> list[str]:
        if item.active and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackPurposeForecastCodePrefixRule:
    prefix: str

    def check(self, item: FallbackPurposeForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackPurposeForecastNameLengthRule:
    max_length: int

    def check(self, item: FallbackPurposeForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackPurposeForecastLabelLengthRule:
    max_length: int

    def check(self, item: FallbackPurposeForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackPurposeForecastRequiredNameRule:
    message: str

    def check(self, item: FallbackPurposeForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackPurposeForecastRequiredCodeRule:
    message: str

    def check(self, item: FallbackPurposeForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackPurposeForecastValidator:
    """Runs every rule of a fallback purpose forecast."""

    rules: list[FallbackPurposeForecastRule]

    def validate(self, item: FallbackPurposeForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackPurposeForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackPurposeForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_purpose_forecast_validator() -> FallbackPurposeForecastValidator:
    return FallbackPurposeForecastValidator(
        rules=[FallbackPurposeForecastActiveGuardRule(limit=3600), FallbackPurposeForecastCodePrefixRule(prefix="REF"), FallbackPurposeForecastNameLengthRule(max_length=3600), FallbackPurposeForecastLabelLengthRule(max_length=255), FallbackPurposeForecastRequiredNameRule(message="fallback purpose forecast needs a value"), FallbackPurposeForecastRequiredCodeRule(message="fallback purpose forecast needs this field")],
    )


class FallbackPurposeForecastStore(Protocol):
    """Keeps fallback purpose forecasts by code."""

    def find(self, code: str) -> FallbackPurposeForecast | None: ...

    def save(self, item: FallbackPurposeForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackPurposeForecast]: ...


@dataclass
class MemoryFallbackPurposeForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackPurposeForecast]
    order: list[str]

    def find(self, code: str) -> FallbackPurposeForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackPurposeForecast) -> None:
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

    def list(self) -> list[FallbackPurposeForecast]:
        out: list[FallbackPurposeForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_purpose_forecast_store() -> FallbackPurposeForecastStore:
    return MemoryFallbackPurposeForecastStore(items={}, order=[])


@dataclass
class CachedFallbackPurposeForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackPurposeForecastStore
    entries: dict[str, FallbackPurposeForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackPurposeForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackPurposeForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackPurposeForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackPurposeForecast]:
        return self.inner.list()


def new_cached_fallback_purpose_forecast_store(
    inner: MemoryFallbackPurposeForecastStore,
    ttl: int,
    clock: Clock,
) -> FallbackPurposeForecastStore:
    return CachedFallbackPurposeForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackPurposeForecastQuery:
    """Selects fallback purpose forecasts. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackPurposeForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackPurposeForecast]) -> list[FallbackPurposeForecast]:
        matched: list[FallbackPurposeForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_purpose_forecasts(
    store: FallbackPurposeForecastStore,
    query: FallbackPurposeForecastQuery,
) -> list[FallbackPurposeForecast]:
    return query.apply(store.list())


class FallbackPurposeForecastModifier(Protocol):
    """One step of the fallback purpose forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackPurposeForecast, value: float) -> float: ...


@dataclass
class PercentFallbackPurposeForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackPurposeForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackPurposeForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackPurposeForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackPurposeForecastUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: FallbackPurposeForecast, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class FallbackPurposeForecastEngine:
    """Runs the fallback purpose forecast steps in order and keeps a trace of each."""

    steps: list[FallbackPurposeForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackPurposeForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackPurposeForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_purpose_forecast_engine() -> FallbackPurposeForecastEngine:
    return FallbackPurposeForecastEngine(
        steps=[PercentFallbackPurposeForecastAdjuster(percent=-13.2), RoundingFallbackPurposeForecastAdjuster(step=0.25), FallbackPurposeForecastUpdatedAtOffsetAdjuster(weight=0.9)],
        trace=[],
        floor=0.8,
        ceiling=92479.4,
    )


def normalize_fallback_purpose_forecast_code(code: str) -> str:
    """Puts a fallback purpose forecast code in its canonical FPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FPF-"):
        return clean
    return f"FPF-{clean.replace(' ', '-')}"


def probe_fallback_purpose_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-purpose-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_masking_rule_snapshots_for_forecast(
    items: list[DefaultMaskingRuleSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_fallback_purpose_forecasts_from_snapshot(
    items: list[DefaultMaskingRuleSnapshot],
) -> list[FallbackPurposeForecast]:
    out: list[FallbackPurposeForecast] = []
    for item in items:
        derived = new_fallback_purpose_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_fallback_purpose_forecast(item: FallbackPurposeForecast) -> str:
    return tiered_masking_rule_cycle_bucket(item.measured_value())
