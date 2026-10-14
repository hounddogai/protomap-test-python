"""Rolling access request rules: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class RollingAccessRequestRuleStatus(StrEnum):
    """Where a rolling access request rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingAccessRequestRule:
    """The record of a rolling access request rule and its current status."""

    code: str
    label: str
    watermark: int
    partition: str
    ratio: float
    freshness_hours: int
    feature_name: str
    summary: str
    schema_version: int
    phone: str
    tags: list[str]
    status: RollingAccessRequestRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestRuleStatus) -> bool:
        match self.status:
            case RollingAccessRequestRuleStatus.PLANNED:
                return next_ == RollingAccessRequestRuleStatus.IN_PROGRESS or next_ == RollingAccessRequestRuleStatus.CANCELLED
            case RollingAccessRequestRuleStatus.SCHEDULED:
                match next_:
                    case RollingAccessRequestRuleStatus.COMPLETED:
                        return True
                return False
            case RollingAccessRequestRuleStatus.IN_PROGRESS:
                match next_:
                    case RollingAccessRequestRuleStatus.COMPLETED | RollingAccessRequestRuleStatus.CANCELLED:
                        return True
                return False
            case RollingAccessRequestRuleStatus.COMPLETED:
                return next_ == RollingAccessRequestRuleStatus.CANCELLED
        return False

    def move_to(self, next_: RollingAccessRequestRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'rolling access request rule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.freshness_hours) * float(self.watermark), 2)

    def copy(self) -> RollingAccessRequestRule:
        return RollingAccessRequestRule(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            partition=self.partition,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            summary=self.summary,
            schema_version=self.schema_version,
            phone=self.phone,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_access_request_rule(code: str, label: str) -> RollingAccessRequestRule:
    """Starts a rolling access request rule in status planned."""
    return RollingAccessRequestRule(
        code=code,
        label=label,
        watermark=0,
        partition="",
        ratio=0.0,
        freshness_hours=0,
        feature_name="",
        summary="",
        schema_version=0,
        phone="",
        tags=[],
        status=RollingAccessRequestRuleStatus.PLANNED,
    )


class RollingAccessRequestRuleStore(Protocol):
    """Keeps rolling access request rules by code."""

    def find(self, code: str) -> RollingAccessRequestRule | None: ...

    def save(self, item: RollingAccessRequestRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestRule]: ...


@dataclass
class MemoryRollingAccessRequestRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestRule]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestRule) -> None:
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

    def list(self) -> list[RollingAccessRequestRule]:
        out: list[RollingAccessRequestRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_rule_store() -> RollingAccessRequestRuleStore:
    return MemoryRollingAccessRequestRuleStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestRuleStore
    entries: dict[str, RollingAccessRequestRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestRule]:
        return self.inner.list()


def new_cached_rolling_access_request_rule_store(
    inner: MemoryRollingAccessRequestRuleStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestRuleStore:
    return CachedRollingAccessRequestRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestRuleQuery:
    """Selects rolling access request rules. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestRule]) -> list[RollingAccessRequestRule]:
        matched: list[RollingAccessRequestRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_rules(
    store: RollingAccessRequestRuleStore,
    query: RollingAccessRequestRuleQuery,
) -> list[RollingAccessRequestRule]:
    return query.apply(store.list())


class RollingAccessRequestRuleFactor(Protocol):
    """One step of the rolling access request rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float: ...


@dataclass
class CapRollingAccessRequestRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingAccessRequestRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingAccessRequestRuleRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class MinimumRollingAccessRequestRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingAccessRequestRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingAccessRequestRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingAccessRequestRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingAccessRequestRuleEngine:
    """Runs the rolling access request rule steps in order and keeps a trace of each."""

    steps: list[RollingAccessRequestRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingAccessRequestRule) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingAccessRequestRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_access_request_rule_engine(flags: Registry) -> RollingAccessRequestRuleEngine:
    return RollingAccessRequestRuleEngine(
        steps=[CapRollingAccessRequestRuleAdjuster(cap=36977.0), TieredRollingAccessRequestRuleAdjuster(bounds=[2808.0, 9376.0], rates=[1.08, 0.88]), RollingAccessRequestRuleRatioOffsetAdjuster(weight=1.13), MinimumRollingAccessRequestRuleAdjuster(minimum=38.6), PercentRollingAccessRequestRuleAdjuster(percent=-14.1), FlaggedRollingAccessRequestRuleAdjuster(flags=flags, flag="rolling-access-request-rule-legacy", percent=-1.4)],
        trace=[],
        floor=0.3,
        ceiling=85174.5,
    )


def rolling_access_request_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_access_request_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
