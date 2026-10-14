"""Schedule overrides: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.policy.snapshot_policy import (
    SnapshotPolicy,
    normalize_snapshot_policy_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleOverrideStatus(StrEnum):
    """Where a schedule override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduleOverride:
    """The record of a schedule override and its current status."""

    code: str
    name: str
    tags: list[str]
    null_ratio: float
    label: str
    dataset_id: str
    external_ref: str
    version: int
    capacity: int
    notes: str
    watermark: int
    status: ScheduleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduleOverrideStatus) -> bool:
        match self.status:
            case ScheduleOverrideStatus.IDLE:
                match next_:
                    case ScheduleOverrideStatus.DRAINING | ScheduleOverrideStatus.STOPPED:
                        return True
                return False
            case ScheduleOverrideStatus.WARMING:
                return next_ == ScheduleOverrideStatus.READY or next_ == ScheduleOverrideStatus.STOPPED
            case ScheduleOverrideStatus.READY:
                match next_:
                    case ScheduleOverrideStatus.DRAINING | ScheduleOverrideStatus.STOPPED:
                        return True
                return False
            case ScheduleOverrideStatus.DRAINING:
                return next_ == ScheduleOverrideStatus.STOPPED
        return False

    def move_to(self, next_: ScheduleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'schedule override'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.capacity) + float(self.version), 2)

    def copy(self) -> ScheduleOverride:
        return ScheduleOverride(
            code=self.code,
            name=self.name,
            tags=self.tags,
            null_ratio=self.null_ratio,
            label=self.label,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            version=self.version,
            capacity=self.capacity,
            notes=self.notes,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schedule_override(code: str, name: str) -> ScheduleOverride:
    """Starts a schedule override in status idle."""
    return ScheduleOverride(
        code=code,
        name=name,
        tags=[],
        null_ratio=0.0,
        label="",
        dataset_id="",
        external_ref="",
        version=0,
        capacity=0,
        notes="",
        watermark=0,
        status=ScheduleOverrideStatus.IDLE,
    )


class ScheduleOverrideRule(Protocol):
    """A rule a schedule override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleOverride) -> list[str]: ...


@dataclass
class ScheduleOverrideAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ScheduleOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is blocked"]
        return []


@dataclass
class ScheduleOverrideRequiredNameRule:
    message: str

    def check(self, item: ScheduleOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleOverrideNameLengthRule:
    max_length: int

    def check(self, item: ScheduleOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleOverrideValidator:
    """Runs every rule of a schedule override."""

    rules: list[ScheduleOverrideRule]

    def validate(self, item: ScheduleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_override_validator() -> ScheduleOverrideValidator:
    return ScheduleOverrideValidator(
        rules=[ScheduleOverrideAllowedNotesRule(allowed=["capped", "capped"]), ScheduleOverrideRequiredNameRule(message="schedule override needs an entry"), ScheduleOverrideCodeLengthRule(max_length=1000), ScheduleOverrideNameLengthRule(max_length=32)],
    )


class ScheduleOverrideStore(Protocol):
    """Keeps schedule overrides by code."""

    def find(self, code: str) -> ScheduleOverride | None: ...

    def save(self, item: ScheduleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleOverride]: ...


@dataclass
class MemoryScheduleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleOverride]
    order: list[str]

    def find(self, code: str) -> ScheduleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleOverride) -> None:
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

    def list(self) -> list[ScheduleOverride]:
        out: list[ScheduleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_override_store() -> ScheduleOverrideStore:
    return MemoryScheduleOverrideStore(items={}, order=[])


@dataclass
class CachedScheduleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleOverrideStore
    entries: dict[str, ScheduleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleOverride]:
        return self.inner.list()


def new_cached_schedule_override_store(
    inner: MemoryScheduleOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduleOverrideStore:
    return CachedScheduleOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleOverrideQuery:
    """Selects schedule overrides. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleOverride]) -> list[ScheduleOverride]:
        matched: list[ScheduleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_overrides(store: ScheduleOverrideStore, query: ScheduleOverrideQuery) -> list[ScheduleOverride]:
    return query.apply(store.list())


class ScheduleOverrideStep(Protocol):
    """One step of the schedule override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleOverride, value: float) -> float: ...


@dataclass
class ScheduleOverrideVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ScheduleOverride, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedScheduleOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameScheduleOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduleOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduleOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduleOverrideEngine:
    """Runs the schedule override steps in order and keeps a trace of each."""

    steps: list[ScheduleOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduleOverride) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schedule_override_engine(flags: Registry) -> ScheduleOverrideEngine:
    return ScheduleOverrideEngine(
        steps=[ScheduleOverrideVersionOffsetAdjuster(weight=0.98), FlaggedScheduleOverrideAdjuster(flags=flags, flag="schedule-override-default", percent=0.3), NameScheduleOverrideAdjuster(factors={"east": 1.13}), TieredScheduleOverrideAdjuster(bounds=[3190.0, 8061.0, 8593.0, 8701.0], rates=[0.99, 0.99, 1.16, 0.88])],
        trace=[],
        floor=0.1,
        ceiling=89191.4,
    )


def classify_schedule_override(score: float) -> str:
    """Names the band a schedule override score falls in."""
    if score < 65.0:
        return "critical"
    if score < 70.2:
        return "medium"
    if score < 77.4:
        return "ok"
    return "high"


def merge_schedule_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_schedule_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def schedule_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_snapshot_policies_for_override(items: list[SnapshotPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_schedule_overrides_from_policy(items: list[SnapshotPolicy]) -> list[ScheduleOverride]:
    out: list[ScheduleOverride] = []
    for item in items:
        derived = new_schedule_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_schedule_override(item: ScheduleOverride) -> str:
    return normalize_snapshot_policy_code(item.code)
