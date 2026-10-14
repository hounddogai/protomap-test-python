"""Adaptive purpose policies: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_proposal.adaptive_access_request_proposal import (
    adaptive_access_request_proposal_weight,
)
from acme_data.domains.governance.access_request.request_proposal.legacy_access_request_preference import (
    LegacyAccessRequestPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptivePurposePolicyStatus(StrEnum):
    """Where a adaptive purpose policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptivePurposePolicy:
    """One adaptive purpose policy, with what the planners need to act on it."""

    code: str
    title: str
    starts_at: int
    dataset_id: str
    attributes: dict[str, str]
    status: AdaptivePurposePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePurposePolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptivePurposePolicyStatus) -> bool:
        match self.status:
            case AdaptivePurposePolicyStatus.PLANNED:
                return next_ == AdaptivePurposePolicyStatus.SCHEDULED or next_ == AdaptivePurposePolicyStatus.CANCELLED
            case AdaptivePurposePolicyStatus.SCHEDULED:
                match next_:
                    case AdaptivePurposePolicyStatus.COMPLETED | AdaptivePurposePolicyStatus.CANCELLED:
                        return True
                return False
            case AdaptivePurposePolicyStatus.IN_PROGRESS:
                match next_:
                    case AdaptivePurposePolicyStatus.COMPLETED:
                        return True
                return False
            case AdaptivePurposePolicyStatus.COMPLETED:
                return next_ == AdaptivePurposePolicyStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptivePurposePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive purpose policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> AdaptivePurposePolicy:
        return AdaptivePurposePolicy(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_purpose_policy(code: str, title: str) -> AdaptivePurposePolicy:
    """Starts a adaptive purpose policy in status planned."""
    return AdaptivePurposePolicy(
        code=code,
        title=title,
        starts_at=0,
        dataset_id="",
        attributes={},
        status=AdaptivePurposePolicyStatus.PLANNED,
    )


class AdaptivePurposePolicyRule(Protocol):
    """A rule a adaptive purpose policy must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePurposePolicy) -> list[str]: ...


@dataclass
class AdaptivePurposePolicyDatasetIdLengthRule:
    max_length: int

    def check(self, item: AdaptivePurposePolicy) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePurposePolicyStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptivePurposePolicy) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptivePurposePolicyCodePrefixRule:
    prefix: str

    def check(self, item: AdaptivePurposePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptivePurposePolicyValidator:
    """Runs every rule of a adaptive purpose policy."""

    rules: list[AdaptivePurposePolicyRule]

    def validate(self, item: AdaptivePurposePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptivePurposePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePurposePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_purpose_policy_validator() -> AdaptivePurposePolicyValidator:
    return AdaptivePurposePolicyValidator(
        rules=[AdaptivePurposePolicyDatasetIdLengthRule(max_length=16), AdaptivePurposePolicyStartsAtRangeRule(min=64, max=80), AdaptivePurposePolicyCodePrefixRule(prefix="REF")],
    )


class AdaptivePurposePolicyStore(Protocol):
    """Keeps adaptive purpose policies by code."""

    def find(self, code: str) -> AdaptivePurposePolicy | None: ...

    def save(self, item: AdaptivePurposePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptivePurposePolicy]: ...


@dataclass
class MemoryAdaptivePurposePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptivePurposePolicy]
    order: list[str]

    def find(self, code: str) -> AdaptivePurposePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptivePurposePolicy) -> None:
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

    def list(self) -> list[AdaptivePurposePolicy]:
        out: list[AdaptivePurposePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_purpose_policy_store() -> AdaptivePurposePolicyStore:
    return MemoryAdaptivePurposePolicyStore(items={}, order=[])


@dataclass
class CachedAdaptivePurposePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptivePurposePolicyStore
    entries: dict[str, AdaptivePurposePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptivePurposePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptivePurposePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptivePurposePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptivePurposePolicy]:
        return self.inner.list()


def new_cached_adaptive_purpose_policy_store(
    inner: MemoryAdaptivePurposePolicyStore,
    ttl: int,
    clock: Clock,
) -> AdaptivePurposePolicyStore:
    return CachedAdaptivePurposePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptivePurposePolicyQuery:
    """Selects adaptive purpose policies. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptivePurposePolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptivePurposePolicy]) -> list[AdaptivePurposePolicy]:
        matched: list[AdaptivePurposePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_purpose_policies(
    store: AdaptivePurposePolicyStore,
    query: AdaptivePurposePolicyQuery,
) -> list[AdaptivePurposePolicy]:
    return query.apply(store.list())


class AdaptivePurposePolicyStep(Protocol):
    """One step of the adaptive purpose policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float: ...


@dataclass
class AdaptivePurposePolicyStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentAdaptivePurposePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptivePurposePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptivePurposePolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptivePurposePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptivePurposePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptivePurposePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptivePurposePolicyEngine:
    """Runs the adaptive purpose policy steps in order and keeps a trace of each."""

    steps: list[AdaptivePurposePolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptivePurposePolicy) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptivePurposePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_purpose_policy_engine(flags: Registry) -> AdaptivePurposePolicyEngine:
    return AdaptivePurposePolicyEngine(
        steps=[AdaptivePurposePolicyStartsAtOffsetAdjuster(weight=1.37), PercentAdaptivePurposePolicyAdjuster(percent=-20.3), TieredAdaptivePurposePolicyAdjuster(bounds=[792.0, 4315.0, 8093.0, 9046.0], rates=[0.98, 0.95, 1.15, 1.12]), FlaggedAdaptivePurposePolicyAdjuster(flags=flags, flag="adaptive-purpose-policy-regional", percent=-4.6), CapAdaptivePurposePolicyAdjuster(cap=10207.0), RoundingAdaptivePurposePolicyAdjuster(step=0.5)],
        trace=[],
        floor=0.3,
        ceiling=81592.4,
    )


def adaptive_purpose_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_purpose_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_access_request_preferences_for_policy(
    items: list[LegacyAccessRequestPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_purpose_policies_from_preference(
    items: list[LegacyAccessRequestPreference],
) -> list[AdaptivePurposePolicy]:
    out: list[AdaptivePurposePolicy] = []
    for item in items:
        derived = new_adaptive_purpose_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_adaptive_purpose_policy(item: AdaptivePurposePolicy) -> float:
    return adaptive_access_request_proposal_weight(7, True)
