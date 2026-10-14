"""Rolling rule set bundles: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingRuleSetBundleStatus(StrEnum):
    """Where a rolling rule set bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingRuleSetBundle:
    """The record of a rolling rule set bundle and its current status."""

    code: str
    title: str
    sample_rate: float
    limit: int
    floor_value: float
    watermark: int
    bytes_scanned: int
    version: int
    budget: float
    pinned: bool
    status: RollingRuleSetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRuleSetBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingRuleSetBundleStatus) -> bool:
        match self.status:
            case RollingRuleSetBundleStatus.IDLE:
                return next_ == RollingRuleSetBundleStatus.STOPPED
            case RollingRuleSetBundleStatus.WARMING:
                match next_:
                    case RollingRuleSetBundleStatus.DRAINING | RollingRuleSetBundleStatus.STOPPED:
                        return True
                return False
            case RollingRuleSetBundleStatus.READY:
                return next_ == RollingRuleSetBundleStatus.STOPPED
            case RollingRuleSetBundleStatus.DRAINING:
                match next_:
                    case RollingRuleSetBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingRuleSetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling rule set bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.watermark) - self.sample_rate, 2)

    def copy(self) -> RollingRuleSetBundle:
        return RollingRuleSetBundle(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            limit=self.limit,
            floor_value=self.floor_value,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            budget=self.budget,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_rule_set_bundle(code: str, title: str) -> RollingRuleSetBundle:
    """Starts a rolling rule set bundle in status idle."""
    return RollingRuleSetBundle(
        code=code,
        title=title,
        sample_rate=0.0,
        limit=0,
        floor_value=0.0,
        watermark=0,
        bytes_scanned=0,
        version=0,
        budget=0.0,
        pinned=False,
        status=RollingRuleSetBundleStatus.IDLE,
    )


class RollingRuleSetBundleRule(Protocol):
    """A rule a rolling rule set bundle must pass. Check returns its problems, or none."""

    def check(self, item: RollingRuleSetBundle) -> list[str]: ...


@dataclass
class RollingRuleSetBundleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RollingRuleSetBundle) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingRuleSetBundlePinnedGuardRule:
    limit: float

    def check(self, item: RollingRuleSetBundle) -> list[str]:
        if item.pinned and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollingRuleSetBundleLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingRuleSetBundle) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingRuleSetBundleCodePrefixRule:
    prefix: str

    def check(self, item: RollingRuleSetBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingRuleSetBundleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingRuleSetBundle) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RollingRuleSetBundleValidator:
    """Runs every rule of a rolling rule set bundle."""

    rules: list[RollingRuleSetBundleRule]

    def validate(self, item: RollingRuleSetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingRuleSetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRuleSetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_rule_set_bundle_validator() -> RollingRuleSetBundleValidator:
    return RollingRuleSetBundleValidator(
        rules=[RollingRuleSetBundleFloorValueRangeRule(min=6.8, max=4736.1), RollingRuleSetBundlePinnedGuardRule(limit=8.2), RollingRuleSetBundleLimitRangeRule(min=120, max=3600), RollingRuleSetBundleCodePrefixRule(prefix="OPS"), RollingRuleSetBundleSampleRateRangeRule(min=6.6, max=4121.2)],
    )


class RollingRuleSetBundleStore(Protocol):
    """Keeps rolling rule set bundles by code."""

    def find(self, code: str) -> RollingRuleSetBundle | None: ...

    def save(self, item: RollingRuleSetBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRuleSetBundle]: ...


@dataclass
class MemoryRollingRuleSetBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRuleSetBundle]
    order: list[str]

    def find(self, code: str) -> RollingRuleSetBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRuleSetBundle) -> None:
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

    def list(self) -> list[RollingRuleSetBundle]:
        out: list[RollingRuleSetBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_rule_set_bundle_store() -> RollingRuleSetBundleStore:
    return MemoryRollingRuleSetBundleStore(items={}, order=[])


@dataclass
class CachedRollingRuleSetBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRuleSetBundleStore
    entries: dict[str, RollingRuleSetBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRuleSetBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRuleSetBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRuleSetBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRuleSetBundle]:
        return self.inner.list()


def new_cached_rolling_rule_set_bundle_store(
    inner: MemoryRollingRuleSetBundleStore,
    ttl: int,
    clock: Clock,
) -> RollingRuleSetBundleStore:
    return CachedRollingRuleSetBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRuleSetBundleQuery:
    """Selects rolling rule set bundles. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRuleSetBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRuleSetBundle]) -> list[RollingRuleSetBundle]:
        matched: list[RollingRuleSetBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_rule_set_bundles(
    store: RollingRuleSetBundleStore,
    query: RollingRuleSetBundleQuery,
) -> list[RollingRuleSetBundle]:
    return query.apply(store.list())


def rolling_rule_set_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_rolling_rule_set_bundle(score: float) -> str:
    """Names the band a rolling rule set bundle score falls in."""
    if score < 22.4:
        return "watch"
    if score < 39.9:
        return "ok"
    if score < 62.1:
        return "critical"
    return "high"


def rolling_rule_set_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_rule_set_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-rule-set-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
