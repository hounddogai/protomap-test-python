"""Rolling idle cluster cycles: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_proposal.default_warehouse_credit_budget import (
    DefaultWarehouseCreditBudget,
)
from acme_data.domains.costops.warehouse_credit.credit_proposal.strict_warehouse_credit_proposal import (
    normalize_strict_warehouse_credit_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingIdleClusterCycleStatus(StrEnum):
    """Where a rolling idle cluster cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingIdleClusterCycle:
    """A rolling idle cluster cycle as the idle cluster team keeps it."""

    code: str
    name: str
    channel: str
    updated_at: int
    reviewer: str
    null_ratio: float
    visible: bool
    bytes_scanned: int
    schema_version: int
    attempts: int
    label: str
    status: RollingIdleClusterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIdleClusterCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingIdleClusterCycleStatus) -> bool:
        match self.status:
            case RollingIdleClusterCycleStatus.REQUESTED:
                return next_ == RollingIdleClusterCycleStatus.REVOKED or next_ == RollingIdleClusterCycleStatus.EXPIRED
            case RollingIdleClusterCycleStatus.GRANTED:
                match next_:
                    case RollingIdleClusterCycleStatus.REVOKED | RollingIdleClusterCycleStatus.EXPIRED:
                        return True
                return False
            case RollingIdleClusterCycleStatus.REVOKED:
                match next_:
                    case RollingIdleClusterCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingIdleClusterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling idle cluster cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.updated_at), 2)

    def copy(self) -> RollingIdleClusterCycle:
        return RollingIdleClusterCycle(
            code=self.code,
            name=self.name,
            channel=self.channel,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            visible=self.visible,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            attempts=self.attempts,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_idle_cluster_cycle(code: str, name: str) -> RollingIdleClusterCycle:
    """Starts a rolling idle cluster cycle in status requested."""
    return RollingIdleClusterCycle(
        code=code,
        name=name,
        channel="",
        updated_at=0,
        reviewer="",
        null_ratio=0.0,
        visible=False,
        bytes_scanned=0,
        schema_version=0,
        attempts=0,
        label="",
        status=RollingIdleClusterCycleStatus.REQUESTED,
    )


class RollingIdleClusterCycleRule(Protocol):
    """A rule a rolling idle cluster cycle must pass. Check returns its problems, or none."""

    def check(self, item: RollingIdleClusterCycle) -> list[str]: ...


@dataclass
class RollingIdleClusterCycleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RollingIdleClusterCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class RollingIdleClusterCycleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RollingIdleClusterCycle) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class RollingIdleClusterCycleNameLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterCycleCodeLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterCycleValidator:
    """Runs every rule of a rolling idle cluster cycle."""

    rules: list[RollingIdleClusterCycleRule]

    def validate(self, item: RollingIdleClusterCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingIdleClusterCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIdleClusterCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_idle_cluster_cycle_validator() -> RollingIdleClusterCycleValidator:
    return RollingIdleClusterCycleValidator(
        rules=[RollingIdleClusterCycleAllowedLabelRule(allowed=["adaptive"]), RollingIdleClusterCycleBytesScannedRangeRule(min=16, max=80), RollingIdleClusterCycleNameLengthRule(max_length=255), RollingIdleClusterCycleCodeLengthRule(max_length=32)],
    )


class RollingIdleClusterCycleStore(Protocol):
    """Keeps rolling idle cluster cycles by code."""

    def find(self, code: str) -> RollingIdleClusterCycle | None: ...

    def save(self, item: RollingIdleClusterCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingIdleClusterCycle]: ...


@dataclass
class MemoryRollingIdleClusterCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingIdleClusterCycle]
    order: list[str]

    def find(self, code: str) -> RollingIdleClusterCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingIdleClusterCycle) -> None:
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

    def list(self) -> list[RollingIdleClusterCycle]:
        out: list[RollingIdleClusterCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_idle_cluster_cycle_store() -> RollingIdleClusterCycleStore:
    return MemoryRollingIdleClusterCycleStore(items={}, order=[])


@dataclass
class CachedRollingIdleClusterCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingIdleClusterCycleStore
    entries: dict[str, RollingIdleClusterCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingIdleClusterCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingIdleClusterCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingIdleClusterCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingIdleClusterCycle]:
        return self.inner.list()


def new_cached_rolling_idle_cluster_cycle_store(
    inner: MemoryRollingIdleClusterCycleStore,
    ttl: int,
    clock: Clock,
) -> RollingIdleClusterCycleStore:
    return CachedRollingIdleClusterCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingIdleClusterCycleQuery:
    """Selects rolling idle cluster cycles. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingIdleClusterCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingIdleClusterCycle]) -> list[RollingIdleClusterCycle]:
        matched: list[RollingIdleClusterCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_idle_cluster_cycles(
    store: RollingIdleClusterCycleStore,
    query: RollingIdleClusterCycleQuery,
) -> list[RollingIdleClusterCycle]:
    return query.apply(store.list())


class RollingIdleClusterCycleModifier(Protocol):
    """One step of the rolling idle cluster cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float: ...


@dataclass
class TieredRollingIdleClusterCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingIdleClusterCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingIdleClusterCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingIdleClusterCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelRollingIdleClusterCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingIdleClusterCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingIdleClusterCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingIdleClusterCycleEngine:
    """Runs the rolling idle cluster cycle steps in order and keeps a trace of each."""

    steps: list[RollingIdleClusterCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingIdleClusterCycle) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingIdleClusterCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_idle_cluster_cycle_engine(flags: Registry) -> RollingIdleClusterCycleEngine:
    return RollingIdleClusterCycleEngine(
        steps=[TieredRollingIdleClusterCycleAdjuster(bounds=[5295.0, 6815.0, 6868.0, 8076.0], rates=[0.87, 1.0, 1.03, 0.95]), FlaggedRollingIdleClusterCycleAdjuster(flags=flags, flag="rolling-idle-cluster-cycle-batched", percent=-2.7), MinimumRollingIdleClusterCycleAdjuster(minimum=37.9), PercentRollingIdleClusterCycleAdjuster(percent=14.7), ChannelRollingIdleClusterCycleAdjuster(factors={"central": 1.26}), CapRollingIdleClusterCycleAdjuster(cap=39777.0)],
        trace=[],
        floor=4.4,
        ceiling=54974.5,
    )


@dataclass
class RollingIdleClusterCycleReport:
    """Totals of rolling idle cluster cycles by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_idle_cluster_cycle_report(
    title: str,
    items: list[RollingIdleClusterCycle],
    clock: Clock,
) -> RollingIdleClusterCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingIdleClusterCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_idle_cluster_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_rolling_idle_cluster_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_idle_cluster_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_warehouse_credit_budgets_for_cycle(
    items: list[DefaultWarehouseCreditBudget],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_rolling_idle_cluster_cycles_from_budget(
    items: list[DefaultWarehouseCreditBudget],
) -> list[RollingIdleClusterCycle]:
    out: list[RollingIdleClusterCycle] = []
    for item in items:
        derived = new_rolling_idle_cluster_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_rolling_idle_cluster_cycle(item: RollingIdleClusterCycle) -> str:
    return normalize_strict_warehouse_credit_proposal_code(item.code)
