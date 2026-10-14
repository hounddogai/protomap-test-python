"""Lenient rule set allocations: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.mapping.profile_mapping import ProfileMapping
from acme_data.domains.quality.profile.mapping.profile_threshold import normalize_profile_threshold_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientRuleSetAllocationStatus(StrEnum):
    """Where a lenient rule set allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientRuleSetAllocation:
    """A lenient rule set allocation. Its code is unique within a tenant."""

    code: str
    label: str
    channel: str
    watermark: int
    reviewer: str
    segment: str
    expires_at: int
    status: LenientRuleSetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRuleSetAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientRuleSetAllocationStatus) -> bool:
        match self.status:
            case LenientRuleSetAllocationStatus.PLANNED:
                match next_:
                    case LenientRuleSetAllocationStatus.SCHEDULED | LenientRuleSetAllocationStatus.IN_PROGRESS:
                        return True
                return False
            case LenientRuleSetAllocationStatus.SCHEDULED:
                match next_:
                    case LenientRuleSetAllocationStatus.IN_PROGRESS | LenientRuleSetAllocationStatus.COMPLETED:
                        return True
                return False
            case LenientRuleSetAllocationStatus.IN_PROGRESS:
                match next_:
                    case LenientRuleSetAllocationStatus.COMPLETED | LenientRuleSetAllocationStatus.CANCELLED:
                        return True
                return False
            case LenientRuleSetAllocationStatus.COMPLETED:
                match next_:
                    case LenientRuleSetAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRuleSetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rule set allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient rule set allocation'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.expires_at) - float(self.watermark), 2)

    def copy(self) -> LenientRuleSetAllocation:
        return LenientRuleSetAllocation(
            code=self.code,
            label=self.label,
            channel=self.channel,
            watermark=self.watermark,
            reviewer=self.reviewer,
            segment=self.segment,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_rule_set_allocation(code: str, label: str) -> LenientRuleSetAllocation:
    """Starts a lenient rule set allocation in status planned."""
    return LenientRuleSetAllocation(
        code=code,
        label=label,
        channel="",
        watermark=0,
        reviewer="",
        segment="",
        expires_at=0,
        status=LenientRuleSetAllocationStatus.PLANNED,
    )


class LenientRuleSetAllocationRule(Protocol):
    """A rule a lenient rule set allocation must pass. Check returns its problems, or none."""

    def check(self, item: LenientRuleSetAllocation) -> list[str]: ...


@dataclass
class LenientRuleSetAllocationLabelLengthRule:
    max_length: int

    def check(self, item: LenientRuleSetAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRuleSetAllocationRequiredChannelRule:
    message: str

    def check(self, item: LenientRuleSetAllocation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetAllocationExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientRuleSetAllocation) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRuleSetAllocationRequiredReviewerRule:
    message: str

    def check(self, item: LenientRuleSetAllocation) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetAllocationCodePrefixRule:
    prefix: str

    def check(self, item: LenientRuleSetAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRuleSetAllocationRequiredLabelRule:
    message: str

    def check(self, item: LenientRuleSetAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRuleSetAllocationValidator:
    """Runs every rule of a lenient rule set allocation."""

    rules: list[LenientRuleSetAllocationRule]

    def validate(self, item: LenientRuleSetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRuleSetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRuleSetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rule_set_allocation_validator() -> LenientRuleSetAllocationValidator:
    return LenientRuleSetAllocationValidator(
        rules=[LenientRuleSetAllocationLabelLengthRule(max_length=86400), LenientRuleSetAllocationRequiredChannelRule(message="lenient rule set allocation needs a value"), LenientRuleSetAllocationExpiresAtRangeRule(min=80, max=255), LenientRuleSetAllocationRequiredReviewerRule(message="lenient rule set allocation needs this field"), LenientRuleSetAllocationCodePrefixRule(prefix="REF"), LenientRuleSetAllocationRequiredLabelRule(message="lenient rule set allocation needs an entry")],
    )


class LenientRuleSetAllocationStore(Protocol):
    """Keeps lenient rule set allocations by code."""

    def find(self, code: str) -> LenientRuleSetAllocation | None: ...

    def save(self, item: LenientRuleSetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRuleSetAllocation]: ...


@dataclass
class MemoryLenientRuleSetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRuleSetAllocation]
    order: list[str]

    def find(self, code: str) -> LenientRuleSetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRuleSetAllocation) -> None:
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

    def list(self) -> list[LenientRuleSetAllocation]:
        out: list[LenientRuleSetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rule_set_allocation_store() -> LenientRuleSetAllocationStore:
    return MemoryLenientRuleSetAllocationStore(items={}, order=[])


@dataclass
class CachedLenientRuleSetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRuleSetAllocationStore
    entries: dict[str, LenientRuleSetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRuleSetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRuleSetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRuleSetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRuleSetAllocation]:
        return self.inner.list()


def new_cached_lenient_rule_set_allocation_store(
    inner: MemoryLenientRuleSetAllocationStore,
    ttl: int,
    clock: Clock,
) -> LenientRuleSetAllocationStore:
    return CachedLenientRuleSetAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRuleSetAllocationQuery:
    """Selects lenient rule set allocations. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRuleSetAllocation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRuleSetAllocation]) -> list[LenientRuleSetAllocation]:
        matched: list[LenientRuleSetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rule_set_allocations(
    store: LenientRuleSetAllocationStore,
    query: LenientRuleSetAllocationQuery,
) -> list[LenientRuleSetAllocation]:
    return query.apply(store.list())


class LenientRuleSetAllocationFactor(Protocol):
    """One step of the lenient rule set allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float: ...


@dataclass
class TieredLenientRuleSetAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientRuleSetAllocationWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RoundingLenientRuleSetAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientRuleSetAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientRuleSetAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelLenientRuleSetAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientRuleSetAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientRuleSetAllocationEngine:
    """Runs the lenient rule set allocation steps in order and keeps a trace of each."""

    steps: list[LenientRuleSetAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientRuleSetAllocation) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[LenientRuleSetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_rule_set_allocation_engine(flags: Registry) -> LenientRuleSetAllocationEngine:
    return LenientRuleSetAllocationEngine(
        steps=[TieredLenientRuleSetAllocationAdjuster(bounds=[1889.0, 4750.0, 9275.0], rates=[0.99, 0.87, 0.84]), LenientRuleSetAllocationWatermarkOffsetAdjuster(weight=0.46), RoundingLenientRuleSetAllocationAdjuster(step=1.0), FlaggedLenientRuleSetAllocationAdjuster(flags=flags, flag="lenient-rule-set-allocation-default", percent=6.8), PercentLenientRuleSetAllocationAdjuster(percent=21.0), ChannelLenientRuleSetAllocationAdjuster(factors={"central": 1.36, "online": 1.24})],
        trace=[],
        floor=1.9,
        ceiling=15506.2,
    )


def normalize_lenient_rule_set_allocation_code(code: str) -> str:
    """Puts a lenient rule set allocation code in its canonical LRSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRSA-"):
        return clean
    return f"LRSA-{clean.replace(' ', '-')}"


def probe_lenient_rule_set_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-rule-set-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_profile_mappings_for_allocation(items: list[ProfileMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_rule_set_allocations_from_mapping(items: list[ProfileMapping]) -> list[LenientRuleSetAllocation]:
    out: list[LenientRuleSetAllocation] = []
    for item in items:
        derived = new_lenient_rule_set_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_lenient_rule_set_allocation(item: LenientRuleSetAllocation) -> str:
    return normalize_profile_threshold_code(item.code)
