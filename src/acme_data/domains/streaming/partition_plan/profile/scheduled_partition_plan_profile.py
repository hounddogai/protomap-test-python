"""Scheduled partition plan profiles: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledPartitionPlanProfileStatus(StrEnum):
    """Where a scheduled partition plan profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledPartitionPlanProfile:
    """One scheduled partition plan profile, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    version: int
    expires_at: int
    sample_rate: float
    drift: float
    accuracy: float
    status: ScheduledPartitionPlanProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledPartitionPlanProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledPartitionPlanProfileStatus) -> bool:
        match self.status:
            case ScheduledPartitionPlanProfileStatus.IDLE:
                return next_ == ScheduledPartitionPlanProfileStatus.READY
            case ScheduledPartitionPlanProfileStatus.WARMING:
                match next_:
                    case ScheduledPartitionPlanProfileStatus.READY | ScheduledPartitionPlanProfileStatus.DRAINING:
                        return True
                return False
            case ScheduledPartitionPlanProfileStatus.READY:
                match next_:
                    case ScheduledPartitionPlanProfileStatus.STOPPED:
                        return True
                return False
            case ScheduledPartitionPlanProfileStatus.DRAINING:
                return next_ == ScheduledPartitionPlanProfileStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledPartitionPlanProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled partition plan profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(self.drift * float(self.expires_at), 2)

    def copy(self) -> ScheduledPartitionPlanProfile:
        return ScheduledPartitionPlanProfile(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            version=self.version,
            expires_at=self.expires_at,
            sample_rate=self.sample_rate,
            drift=self.drift,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_partition_plan_profile(code: str, label: str) -> ScheduledPartitionPlanProfile:
    """Starts a scheduled partition plan profile in status idle."""
    return ScheduledPartitionPlanProfile(
        code=code,
        label=label,
        created_at=0,
        version=0,
        expires_at=0,
        sample_rate=0.0,
        drift=0.0,
        accuracy=0.0,
        status=ScheduledPartitionPlanProfileStatus.IDLE,
    )


class ScheduledPartitionPlanProfileRule(Protocol):
    """A rule a scheduled partition plan profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledPartitionPlanProfile) -> list[str]: ...


@dataclass
class ScheduledPartitionPlanProfileCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledPartitionPlanProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledPartitionPlanProfileRequiredLabelRule:
    message: str

    def check(self, item: ScheduledPartitionPlanProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledPartitionPlanProfileCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledPartitionPlanProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledPartitionPlanProfileSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledPartitionPlanProfile) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ScheduledPartitionPlanProfileValidator:
    """Runs every rule of a scheduled partition plan profile."""

    rules: list[ScheduledPartitionPlanProfileRule]

    def validate(self, item: ScheduledPartitionPlanProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledPartitionPlanProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledPartitionPlanProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_partition_plan_profile_validator() -> ScheduledPartitionPlanProfileValidator:
    return ScheduledPartitionPlanProfileValidator(
        rules=[ScheduledPartitionPlanProfileCodePrefixRule(prefix="REF"), ScheduledPartitionPlanProfileRequiredLabelRule(message="scheduled partition plan profile needs this field"), ScheduledPartitionPlanProfileCodeLengthRule(max_length=255), ScheduledPartitionPlanProfileSampleRateRangeRule(min=1.5, max=4186.6)],
    )


class ScheduledPartitionPlanProfileStore(Protocol):
    """Keeps scheduled partition plan profiles by code."""

    def find(self, code: str) -> ScheduledPartitionPlanProfile | None: ...

    def save(self, item: ScheduledPartitionPlanProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledPartitionPlanProfile]: ...


@dataclass
class MemoryScheduledPartitionPlanProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledPartitionPlanProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledPartitionPlanProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledPartitionPlanProfile) -> None:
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

    def list(self) -> list[ScheduledPartitionPlanProfile]:
        out: list[ScheduledPartitionPlanProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_partition_plan_profile_store() -> ScheduledPartitionPlanProfileStore:
    return MemoryScheduledPartitionPlanProfileStore(items={}, order=[])


@dataclass
class CachedScheduledPartitionPlanProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledPartitionPlanProfileStore
    entries: dict[str, ScheduledPartitionPlanProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledPartitionPlanProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledPartitionPlanProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledPartitionPlanProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledPartitionPlanProfile]:
        return self.inner.list()


def new_cached_scheduled_partition_plan_profile_store(
    inner: MemoryScheduledPartitionPlanProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledPartitionPlanProfileStore:
    return CachedScheduledPartitionPlanProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledPartitionPlanProfileQuery:
    """Selects scheduled partition plan profiles. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledPartitionPlanProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledPartitionPlanProfile]) -> list[ScheduledPartitionPlanProfile]:
        matched: list[ScheduledPartitionPlanProfile] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_partition_plan_profiles(
    store: ScheduledPartitionPlanProfileStore,
    query: ScheduledPartitionPlanProfileQuery,
) -> list[ScheduledPartitionPlanProfile]:
    return query.apply(store.list())


class ScheduledPartitionPlanProfileModifier(Protocol):
    """One step of the scheduled partition plan profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledPartitionPlanProfile, value: float) -> float: ...


@dataclass
class FlaggedScheduledPartitionPlanProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledPartitionPlanProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledPartitionPlanProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledPartitionPlanProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledPartitionPlanProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledPartitionPlanProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledPartitionPlanProfileEngine:
    """Runs the scheduled partition plan profile steps in order and keeps a trace of each."""

    steps: list[ScheduledPartitionPlanProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledPartitionPlanProfile) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledPartitionPlanProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_partition_plan_profile_engine(flags: Registry) -> ScheduledPartitionPlanProfileEngine:
    return ScheduledPartitionPlanProfileEngine(
        steps=[FlaggedScheduledPartitionPlanProfileAdjuster(flags=flags, flag="scheduled-partition-plan-profile-manual", percent=-7.8), PercentScheduledPartitionPlanProfileAdjuster(percent=-11.1), RoundingScheduledPartitionPlanProfileAdjuster(step=0.1)],
        trace=[],
        floor=3.8,
        ceiling=5108.9,
    )


@dataclass
class ScheduledPartitionPlanProfileView:
    """How screens and exports show a scheduled partition plan profile."""

    code_text: str
    label: str
    created_at: str
    version: str
    expires_at: str
    sample_rate_text: str
    drift_text: str
    accuracy: str
    status_label: str


def to_scheduled_partition_plan_profile_view(
    item: ScheduledPartitionPlanProfile,
) -> ScheduledPartitionPlanProfileView:
    return ScheduledPartitionPlanProfileView(
        code_text=item.code,
        label=truncate(item.label, 80),
        created_at=str(item.created_at),
        version=str(item.version),
        expires_at=str(item.expires_at),
        sample_rate_text=format(item.sample_rate, ".2f"),
        drift_text=format(item.drift, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_partition_plan_profile_views(
    items: list[ScheduledPartitionPlanProfile],
) -> list[ScheduledPartitionPlanProfileView]:
    views: list[ScheduledPartitionPlanProfileView] = []
    for item in items:
        views.append(to_scheduled_partition_plan_profile_view(item))
    return views


def sum_scheduled_partition_plan_profile_view(view: ScheduledPartitionPlanProfileView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_version = int(view.version)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_created_at) + float(parsed_version) + float(parsed_expires_at)


@dataclass
class ScheduledPartitionPlanProfileWorkflow:
    """Moves scheduled partition plan profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduledPartitionPlanProfileStore
    validator: ScheduledPartitionPlanProfileValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledPartitionPlanProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled partition plan profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledPartitionPlanProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled partition plan profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledPartitionPlanProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled partition plan profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_partition_plan_profile_workflow(
    store: ScheduledPartitionPlanProfileStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledPartitionPlanProfileWorkflow:
    return ScheduledPartitionPlanProfileWorkflow(
        store=store,
        validator=default_scheduled_partition_plan_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_partition_plan_profile_engine(flags),
    )


def scheduled_partition_plan_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_scheduled_partition_plan_profile_code(code: str) -> str:
    """Puts a scheduled partition plan profile code in its canonical SPPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPPP-"):
        return clean
    return f"SPPP-{clean.replace(' ', '-')}"
