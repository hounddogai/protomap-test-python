"""Batched masking rule rollups: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.manifests.masking_rule_manifest import MaskingRuleManifest
from acme_data.domains.governance.masking_rule.manifests.masking_rule_template import classify_masking_rule_template
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedMaskingRuleRollupStatus(StrEnum):
    """Where a batched masking rule rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedMaskingRuleRollup:
    """A batched masking rule rollup as the masking rule team keeps it."""

    code: str
    label: str
    title: str
    unit: str
    contact_email: str
    phone: str
    starts_at: int
    drift: float
    name: str
    status: BatchedMaskingRuleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMaskingRuleRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedMaskingRuleRollupStatus) -> bool:
        match self.status:
            case BatchedMaskingRuleRollupStatus.REQUESTED:
                match next_:
                    case BatchedMaskingRuleRollupStatus.REVOKED:
                        return True
                return False
            case BatchedMaskingRuleRollupStatus.GRANTED:
                match next_:
                    case BatchedMaskingRuleRollupStatus.REVOKED | BatchedMaskingRuleRollupStatus.EXPIRED:
                        return True
                return False
            case BatchedMaskingRuleRollupStatus.REVOKED:
                return next_ == BatchedMaskingRuleRollupStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedMaskingRuleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched masking rule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) + self.drift, 2)

    def copy(self) -> BatchedMaskingRuleRollup:
        return BatchedMaskingRuleRollup(
            code=self.code,
            label=self.label,
            title=self.title,
            unit=self.unit,
            contact_email=self.contact_email,
            phone=self.phone,
            starts_at=self.starts_at,
            drift=self.drift,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_masking_rule_rollup(code: str, label: str) -> BatchedMaskingRuleRollup:
    """Starts a batched masking rule rollup in status requested."""
    return BatchedMaskingRuleRollup(
        code=code,
        label=label,
        title="",
        unit="",
        contact_email="",
        phone="",
        starts_at=0,
        drift=0.0,
        name="",
        status=BatchedMaskingRuleRollupStatus.REQUESTED,
    )


class BatchedMaskingRuleRollupRule(Protocol):
    """A rule a batched masking rule rollup must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMaskingRuleRollup) -> list[str]: ...


@dataclass
class BatchedMaskingRuleRollupRequiredLabelRule:
    message: str

    def check(self, item: BatchedMaskingRuleRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMaskingRuleRollupRequiredCodeRule:
    message: str

    def check(self, item: BatchedMaskingRuleRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMaskingRuleRollupCodePrefixRule:
    prefix: str

    def check(self, item: BatchedMaskingRuleRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedMaskingRuleRollupValidator:
    """Runs every rule of a batched masking rule rollup."""

    rules: list[BatchedMaskingRuleRollupRule]

    def validate(self, item: BatchedMaskingRuleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMaskingRuleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMaskingRuleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_masking_rule_rollup_validator() -> BatchedMaskingRuleRollupValidator:
    return BatchedMaskingRuleRollupValidator(
        rules=[BatchedMaskingRuleRollupRequiredLabelRule(message="batched masking rule rollup needs an entry"), BatchedMaskingRuleRollupRequiredCodeRule(message="batched masking rule rollup needs a value"), BatchedMaskingRuleRollupCodePrefixRule(prefix="ACM")],
    )


class BatchedMaskingRuleRollupStore(Protocol):
    """Keeps batched masking rule rollups by code."""

    def find(self, code: str) -> BatchedMaskingRuleRollup | None: ...

    def save(self, item: BatchedMaskingRuleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMaskingRuleRollup]: ...


@dataclass
class MemoryBatchedMaskingRuleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMaskingRuleRollup]
    order: list[str]

    def find(self, code: str) -> BatchedMaskingRuleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMaskingRuleRollup) -> None:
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

    def list(self) -> list[BatchedMaskingRuleRollup]:
        out: list[BatchedMaskingRuleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_masking_rule_rollup_store() -> BatchedMaskingRuleRollupStore:
    return MemoryBatchedMaskingRuleRollupStore(items={}, order=[])


@dataclass
class CachedBatchedMaskingRuleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMaskingRuleRollupStore
    entries: dict[str, BatchedMaskingRuleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMaskingRuleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMaskingRuleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMaskingRuleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMaskingRuleRollup]:
        return self.inner.list()


def new_cached_batched_masking_rule_rollup_store(
    inner: MemoryBatchedMaskingRuleRollupStore,
    ttl: int,
    clock: Clock,
) -> BatchedMaskingRuleRollupStore:
    return CachedBatchedMaskingRuleRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMaskingRuleRollupQuery:
    """Selects batched masking rule rollups. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMaskingRuleRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMaskingRuleRollup]) -> list[BatchedMaskingRuleRollup]:
        matched: list[BatchedMaskingRuleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_masking_rule_rollups(
    store: BatchedMaskingRuleRollupStore,
    query: BatchedMaskingRuleRollupQuery,
) -> list[BatchedMaskingRuleRollup]:
    return query.apply(store.list())


class BatchedMaskingRuleRollupModifier(Protocol):
    """One step of the batched masking rule rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float: ...


@dataclass
class CapBatchedMaskingRuleRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitBatchedMaskingRuleRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedMaskingRuleRollupStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentBatchedMaskingRuleRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedMaskingRuleRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedMaskingRuleRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedMaskingRuleRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedMaskingRuleRollupEngine:
    """Runs the batched masking rule rollup steps in order and keeps a trace of each."""

    steps: list[BatchedMaskingRuleRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedMaskingRuleRollup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMaskingRuleRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_masking_rule_rollup_engine(flags: Registry) -> BatchedMaskingRuleRollupEngine:
    return BatchedMaskingRuleRollupEngine(
        steps=[CapBatchedMaskingRuleRollupAdjuster(cap=29290.0), UnitBatchedMaskingRuleRollupAdjuster(factors={"retail": 1.04, "central": 1.36}), BatchedMaskingRuleRollupStartsAtOffsetAdjuster(weight=1.09), PercentBatchedMaskingRuleRollupAdjuster(percent=7.2), MinimumBatchedMaskingRuleRollupAdjuster(minimum=3.8), FlaggedBatchedMaskingRuleRollupAdjuster(flags=flags, flag="batched-masking-rule-rollup-primary", percent=-3.1)],
        trace=[],
        floor=1.9,
        ceiling=37544.3,
    )


def batched_masking_rule_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77613.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77613.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_masking_rule_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def batched_masking_rule_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_masking_rule_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_masking_rule_manifests_for_rollup(items: list[MaskingRuleManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_batched_masking_rule_rollups_from_manifest(
    items: list[MaskingRuleManifest],
) -> list[BatchedMaskingRuleRollup]:
    out: list[BatchedMaskingRuleRollup] = []
    for item in items:
        derived = new_batched_masking_rule_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_batched_masking_rule_rollup(item: BatchedMaskingRuleRollup) -> str:
    return classify_masking_rule_template(item.projected_volume())
