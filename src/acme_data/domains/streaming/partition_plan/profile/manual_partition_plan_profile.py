"""Manual partition plan profiles: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualPartitionPlanProfileStatus(StrEnum):
    """Where a manual partition plan profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualPartitionPlanProfile:
    """One manual partition plan profile, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    capacity: int
    summary: str
    visible: bool
    batch_size: int
    row_count: int
    status: ManualPartitionPlanProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPartitionPlanProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualPartitionPlanProfileStatus) -> bool:
        match self.status:
            case ManualPartitionPlanProfileStatus.IDLE:
                return next_ == ManualPartitionPlanProfileStatus.DRAINING
            case ManualPartitionPlanProfileStatus.WARMING:
                return next_ == ManualPartitionPlanProfileStatus.READY or next_ == ManualPartitionPlanProfileStatus.DRAINING
            case ManualPartitionPlanProfileStatus.READY:
                match next_:
                    case ManualPartitionPlanProfileStatus.DRAINING | ManualPartitionPlanProfileStatus.STOPPED:
                        return True
                return False
            case ManualPartitionPlanProfileStatus.DRAINING:
                match next_:
                    case ManualPartitionPlanProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualPartitionPlanProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual partition plan profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual partition plan profile'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.quantity) - float(self.batch_size), 2)

    def copy(self) -> ManualPartitionPlanProfile:
        return ManualPartitionPlanProfile(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            capacity=self.capacity,
            summary=self.summary,
            visible=self.visible,
            batch_size=self.batch_size,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_partition_plan_profile(code: str, label: str) -> ManualPartitionPlanProfile:
    """Starts a manual partition plan profile in status idle."""
    return ManualPartitionPlanProfile(
        code=code,
        label=label,
        quantity=0,
        capacity=0,
        summary="",
        visible=False,
        batch_size=0,
        row_count=0,
        status=ManualPartitionPlanProfileStatus.IDLE,
    )


class ManualPartitionPlanProfileRule(Protocol):
    """A rule a manual partition plan profile must pass. Check returns its problems, or none."""

    def check(self, item: ManualPartitionPlanProfile) -> list[str]: ...


@dataclass
class ManualPartitionPlanProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ManualPartitionPlanProfile) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ManualPartitionPlanProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualPartitionPlanProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ManualPartitionPlanProfileRequiredSummaryRule:
    message: str

    def check(self, item: ManualPartitionPlanProfile) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPartitionPlanProfileValidator:
    """Runs every rule of a manual partition plan profile."""

    rules: list[ManualPartitionPlanProfileRule]

    def validate(self, item: ManualPartitionPlanProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPartitionPlanProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPartitionPlanProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_partition_plan_profile_validator() -> ManualPartitionPlanProfileValidator:
    return ManualPartitionPlanProfileValidator(
        rules=[ManualPartitionPlanProfileRowCountRangeRule(min=32, max=255), ManualPartitionPlanProfileAllowedCodeRule(allowed=["lenient", "default"]), ManualPartitionPlanProfileRequiredSummaryRule(message="manual partition plan profile needs this field")],
    )


class ManualPartitionPlanProfileStore(Protocol):
    """Keeps manual partition plan profiles by code."""

    def find(self, code: str) -> ManualPartitionPlanProfile | None: ...

    def save(self, item: ManualPartitionPlanProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPartitionPlanProfile]: ...


@dataclass
class MemoryManualPartitionPlanProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPartitionPlanProfile]
    order: list[str]

    def find(self, code: str) -> ManualPartitionPlanProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPartitionPlanProfile) -> None:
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

    def list(self) -> list[ManualPartitionPlanProfile]:
        out: list[ManualPartitionPlanProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_partition_plan_profile_store() -> ManualPartitionPlanProfileStore:
    return MemoryManualPartitionPlanProfileStore(items={}, order=[])


@dataclass
class CachedManualPartitionPlanProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPartitionPlanProfileStore
    entries: dict[str, ManualPartitionPlanProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPartitionPlanProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPartitionPlanProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPartitionPlanProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPartitionPlanProfile]:
        return self.inner.list()


def new_cached_manual_partition_plan_profile_store(
    inner: MemoryManualPartitionPlanProfileStore,
    ttl: int,
    clock: Clock,
) -> ManualPartitionPlanProfileStore:
    return CachedManualPartitionPlanProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPartitionPlanProfileQuery:
    """Selects manual partition plan profiles. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPartitionPlanProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPartitionPlanProfile]) -> list[ManualPartitionPlanProfile]:
        matched: list[ManualPartitionPlanProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_partition_plan_profiles(
    store: ManualPartitionPlanProfileStore,
    query: ManualPartitionPlanProfileQuery,
) -> list[ManualPartitionPlanProfile]:
    return query.apply(store.list())


def merge_manual_partition_plan_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_partition_plan_profile(score: float) -> str:
    """Names the band a manual partition plan profile score falls in."""
    if score < 25.9:
        return "watch"
    if score < 35.0:
        return "ok"
    if score < 87.2:
        return "high"
    return "elevated"


def probe_manual_partition_plan_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-partition-plan-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
