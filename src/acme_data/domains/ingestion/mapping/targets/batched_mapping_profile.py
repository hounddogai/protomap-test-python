"""Batched mapping profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedMappingProfileStatus(StrEnum):
    """Where a batched mapping profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedMappingProfile:
    """A batched mapping profile as the mapping team keeps it."""

    code: str
    name: str
    cost: float
    expires_at: int
    schema_version: int
    partition: str
    floor_value: float
    channel: str
    title: str
    status: BatchedMappingProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMappingProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedMappingProfileStatus) -> bool:
        match self.status:
            case BatchedMappingProfileStatus.PROPOSED:
                return next_ == BatchedMappingProfileStatus.WITHDRAWN
            case BatchedMappingProfileStatus.APPROVED:
                return next_ == BatchedMappingProfileStatus.WITHDRAWN
            case BatchedMappingProfileStatus.REJECTED:
                match next_:
                    case BatchedMappingProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedMappingProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched mapping profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'batched mapping profile'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.cost - float(self.schema_version), 2)

    def copy(self) -> BatchedMappingProfile:
        return BatchedMappingProfile(
            code=self.code,
            name=self.name,
            cost=self.cost,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            partition=self.partition,
            floor_value=self.floor_value,
            channel=self.channel,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_mapping_profile(code: str, name: str) -> BatchedMappingProfile:
    """Starts a batched mapping profile in status proposed."""
    return BatchedMappingProfile(
        code=code,
        name=name,
        cost=0.0,
        expires_at=0,
        schema_version=0,
        partition="",
        floor_value=0.0,
        channel="",
        title="",
        status=BatchedMappingProfileStatus.PROPOSED,
    )


class BatchedMappingProfileRule(Protocol):
    """A rule a batched mapping profile must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMappingProfile) -> list[str]: ...


@dataclass
class BatchedMappingProfileRequiredCodeRule:
    message: str

    def check(self, item: BatchedMappingProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMappingProfileCodePrefixRule:
    prefix: str

    def check(self, item: BatchedMappingProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedMappingProfilePartitionLengthRule:
    max_length: int

    def check(self, item: BatchedMappingProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMappingProfileExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMappingProfile) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class BatchedMappingProfileSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedMappingProfile) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedMappingProfileValidator:
    """Runs every rule of a batched mapping profile."""

    rules: list[BatchedMappingProfileRule]

    def validate(self, item: BatchedMappingProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMappingProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMappingProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_mapping_profile_validator() -> BatchedMappingProfileValidator:
    return BatchedMappingProfileValidator(
        rules=[BatchedMappingProfileRequiredCodeRule(message="batched mapping profile needs an entry"), BatchedMappingProfileCodePrefixRule(prefix="OPS"), BatchedMappingProfilePartitionLengthRule(max_length=1000), BatchedMappingProfileExpiresAtRangeRule(min=16, max=32), BatchedMappingProfileSchemaVersionRangeRule(min=32, max=80)],
    )


class BatchedMappingProfileStore(Protocol):
    """Keeps batched mapping profiles by code."""

    def find(self, code: str) -> BatchedMappingProfile | None: ...

    def save(self, item: BatchedMappingProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMappingProfile]: ...


@dataclass
class MemoryBatchedMappingProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMappingProfile]
    order: list[str]

    def find(self, code: str) -> BatchedMappingProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMappingProfile) -> None:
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

    def list(self) -> list[BatchedMappingProfile]:
        out: list[BatchedMappingProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_mapping_profile_store() -> BatchedMappingProfileStore:
    return MemoryBatchedMappingProfileStore(items={}, order=[])


@dataclass
class CachedBatchedMappingProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMappingProfileStore
    entries: dict[str, BatchedMappingProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMappingProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMappingProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMappingProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMappingProfile]:
        return self.inner.list()


def new_cached_batched_mapping_profile_store(
    inner: MemoryBatchedMappingProfileStore,
    ttl: int,
    clock: Clock,
) -> BatchedMappingProfileStore:
    return CachedBatchedMappingProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMappingProfileQuery:
    """Selects batched mapping profiles. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMappingProfile) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMappingProfile]) -> list[BatchedMappingProfile]:
        matched: list[BatchedMappingProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_mapping_profiles(
    store: BatchedMappingProfileStore,
    query: BatchedMappingProfileQuery,
) -> list[BatchedMappingProfile]:
    return query.apply(store.list())


class BatchedMappingProfileFactor(Protocol):
    """One step of the batched mapping profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMappingProfile, value: float) -> float: ...


@dataclass
class RoundingBatchedMappingProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMappingProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedMappingProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMappingProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedMappingProfileExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: BatchedMappingProfile, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class PercentBatchedMappingProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedMappingProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedMappingProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedMappingProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelBatchedMappingProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedMappingProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedMappingProfileEngine:
    """Runs the batched mapping profile steps in order and keeps a trace of each."""

    steps: list[BatchedMappingProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedMappingProfile) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMappingProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_mapping_profile_engine() -> BatchedMappingProfileEngine:
    return BatchedMappingProfileEngine(
        steps=[RoundingBatchedMappingProfileAdjuster(step=0.05), TieredBatchedMappingProfileAdjuster(bounds=[2891.0, 4432.0, 5852.0, 8247.0], rates=[1.13, 1.11, 0.94, 1.0]), BatchedMappingProfileExpiresAtOffsetAdjuster(weight=0.11), PercentBatchedMappingProfileAdjuster(percent=-19.7), CapBatchedMappingProfileAdjuster(cap=14415.0), ChannelBatchedMappingProfileAdjuster(factors={"online": 1.36, "retail": 1.25, "south": 0.81})],
        trace=[],
        floor=0.2,
        ceiling=77130.6,
    )


@dataclass
class BatchedMappingProfileView:
    """How screens and exports show a batched mapping profile."""

    code_text: str
    name: str
    cost: str
    expires_at_text: str
    schema_version_text: str
    partition: str
    floor_value: str
    channel: str
    title_text: str
    status_label: str


def to_batched_mapping_profile_view(item: BatchedMappingProfile) -> BatchedMappingProfileView:
    return BatchedMappingProfileView(
        code_text=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        expires_at_text=str(item.expires_at),
        schema_version_text=str(item.schema_version),
        partition=item.partition,
        floor_value=format(item.floor_value, ".2f"),
        channel=item.channel,
        title_text=truncate(item.title, 120),
        status_label=f"{item.status}".upper(),
    )


def to_batched_mapping_profile_views(items: list[BatchedMappingProfile]) -> list[BatchedMappingProfileView]:
    views: list[BatchedMappingProfileView] = []
    for item in items:
        views.append(to_batched_mapping_profile_view(item))
    return views


def sum_batched_mapping_profile_view(view: BatchedMappingProfileView) -> float:
    parsed_cost = float(view.cost)
    parsed_expires_at = int(view.expires_at_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_cost + float(parsed_expires_at) + float(parsed_schema_version)


@dataclass
class BatchedMappingProfileService:
    """Moves batched mapping profiles through their life cycle and keeps a journal of what it did."""

    store: BatchedMappingProfileStore
    validator: BatchedMappingProfileValidator
    clock: Clock
    journal: list[str]
    engine: BatchedMappingProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched mapping profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedMappingProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched mapping profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedMappingProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched mapping profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_mapping_profile_service(
    store: BatchedMappingProfileStore,
    clock: Clock,
) -> BatchedMappingProfileService:
    return BatchedMappingProfileService(
        store=store,
        validator=default_batched_mapping_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_mapping_profile_engine(),
    )


def probe_batched_mapping_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-mapping-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_mapping_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def batched_mapping_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
