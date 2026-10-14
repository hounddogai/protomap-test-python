"""Weighted audit groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedAuditGroupStatus(StrEnum):
    """Where a weighted audit group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedAuditGroup:
    """One weighted audit group, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    retries: int
    job_id: str
    unit: str
    ceiling: float
    pinned: bool
    name: str
    timezone: str
    budget: float
    status: WeightedAuditGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditGroupStatus) -> bool:
        match self.status:
            case WeightedAuditGroupStatus.CREATED:
                match next_:
                    case WeightedAuditGroupStatus.PUBLISHED:
                        return True
                return False
            case WeightedAuditGroupStatus.VALIDATED:
                return next_ == WeightedAuditGroupStatus.PUBLISHED or next_ == WeightedAuditGroupStatus.RETIRED
            case WeightedAuditGroupStatus.PUBLISHED:
                return next_ == WeightedAuditGroupStatus.RETIRED
        return False

    def move_to(self, next_: WeightedAuditGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.retries) * self.ceiling, 2)

    def copy(self) -> WeightedAuditGroup:
        return WeightedAuditGroup(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            retries=self.retries,
            job_id=self.job_id,
            unit=self.unit,
            ceiling=self.ceiling,
            pinned=self.pinned,
            name=self.name,
            timezone=self.timezone,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_audit_group(code: str, label: str) -> WeightedAuditGroup:
    """Starts a weighted audit group in status created."""
    return WeightedAuditGroup(
        code=code,
        label=label,
        updated_at=0,
        retries=0,
        job_id="",
        unit="",
        ceiling=0.0,
        pinned=False,
        name="",
        timezone="",
        budget=0.0,
        status=WeightedAuditGroupStatus.CREATED,
    )


class WeightedAuditGroupRule(Protocol):
    """A rule a weighted audit group must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditGroup) -> list[str]: ...


@dataclass
class WeightedAuditGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedAuditGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class WeightedAuditGroupPinnedGuardRule:
    limit: int

    def check(self, item: WeightedAuditGroup) -> list[str]:
        if item.pinned and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class WeightedAuditGroupCodePrefixRule:
    prefix: str

    def check(self, item: WeightedAuditGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedAuditGroupCodeLengthRule:
    max_length: int

    def check(self, item: WeightedAuditGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditGroupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAuditGroup) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class WeightedAuditGroupValidator:
    """Runs every rule of a weighted audit group."""

    rules: list[WeightedAuditGroupRule]

    def validate(self, item: WeightedAuditGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAuditGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_group_validator() -> WeightedAuditGroupValidator:
    return WeightedAuditGroupValidator(
        rules=[WeightedAuditGroupAllowedCodeRule(allowed=["legacy", "manual", "weighted"]), WeightedAuditGroupPinnedGuardRule(limit=16), WeightedAuditGroupCodePrefixRule(prefix="OPS"), WeightedAuditGroupCodeLengthRule(max_length=86400), WeightedAuditGroupRetriesRangeRule(min=16, max=64)],
    )


class WeightedAuditGroupStore(Protocol):
    """Keeps weighted audit groups by code."""

    def find(self, code: str) -> WeightedAuditGroup | None: ...

    def save(self, item: WeightedAuditGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditGroup]: ...


@dataclass
class MemoryWeightedAuditGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditGroup]
    order: list[str]

    def find(self, code: str) -> WeightedAuditGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditGroup) -> None:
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

    def list(self) -> list[WeightedAuditGroup]:
        out: list[WeightedAuditGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_group_store() -> WeightedAuditGroupStore:
    return MemoryWeightedAuditGroupStore(items={}, order=[])


@dataclass
class CachedWeightedAuditGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditGroupStore
    entries: dict[str, WeightedAuditGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditGroup]:
        return self.inner.list()


def new_cached_weighted_audit_group_store(
    inner: MemoryWeightedAuditGroupStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditGroupStore:
    return CachedWeightedAuditGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditGroupQuery:
    """Selects weighted audit groups. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditGroup]) -> list[WeightedAuditGroup]:
        matched: list[WeightedAuditGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_groups(
    store: WeightedAuditGroupStore,
    query: WeightedAuditGroupQuery,
) -> list[WeightedAuditGroup]:
    return query.apply(store.list())


class WeightedAuditGroupStep(Protocol):
    """One step of the weighted audit group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAuditGroup, value: float) -> float: ...


@dataclass
class RoundingWeightedAuditGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAuditGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedAuditGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedAuditGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitWeightedAuditGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedAuditGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedAuditGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAuditGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedAuditGroupEngine:
    """Runs the weighted audit group steps in order and keeps a trace of each."""

    steps: list[WeightedAuditGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedAuditGroup) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[WeightedAuditGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_audit_group_engine() -> WeightedAuditGroupEngine:
    return WeightedAuditGroupEngine(
        steps=[RoundingWeightedAuditGroupAdjuster(step=0.25), PercentWeightedAuditGroupAdjuster(percent=18.3), UnitWeightedAuditGroupAdjuster(factors={"south": 1.39, "east": 1.04, "north": 0.78}), TieredWeightedAuditGroupAdjuster(bounds=[1120.0, 8598.0], rates=[0.86, 0.99])],
        trace=[],
        floor=3.2,
        ceiling=27996.8,
    )


def weighted_audit_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_audit_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-audit-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_audit_group_code(code: str) -> str:
    """Puts a weighted audit group code in its canonical WAG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAG-"):
        return clean
    return f"WAG-{clean.replace(' ', '-')}"


def weighted_audit_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
