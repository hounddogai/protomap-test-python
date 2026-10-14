"""Legacy partition plan profiles: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class LegacyPartitionPlanProfileStatus(StrEnum):
    """Where a legacy partition plan profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyPartitionPlanProfile:
    """The record of a legacy partition plan profile and its current status."""

    code: str
    label: str
    pinned: bool
    phone: str
    duration_minutes: int
    priority: int
    status: LegacyPartitionPlanProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPartitionPlanProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyPartitionPlanProfileStatus) -> bool:
        match self.status:
            case LegacyPartitionPlanProfileStatus.CREATED:
                return next_ == LegacyPartitionPlanProfileStatus.VALIDATED
            case LegacyPartitionPlanProfileStatus.VALIDATED:
                match next_:
                    case LegacyPartitionPlanProfileStatus.PUBLISHED | LegacyPartitionPlanProfileStatus.RETIRED:
                        return True
                return False
            case LegacyPartitionPlanProfileStatus.PUBLISHED:
                return next_ == LegacyPartitionPlanProfileStatus.RETIRED
        return False

    def move_to(self, next_: LegacyPartitionPlanProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy partition plan profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy partition plan profile'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.priority) - float(self.duration_minutes), 2)

    def copy(self) -> LegacyPartitionPlanProfile:
        return LegacyPartitionPlanProfile(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_partition_plan_profile(code: str, label: str) -> LegacyPartitionPlanProfile:
    """Starts a legacy partition plan profile in status created."""
    return LegacyPartitionPlanProfile(
        code=code,
        label=label,
        pinned=False,
        phone="",
        duration_minutes=0,
        priority=0,
        status=LegacyPartitionPlanProfileStatus.CREATED,
    )


class LegacyPartitionPlanProfileRule(Protocol):
    """A rule a legacy partition plan profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPartitionPlanProfile) -> list[str]: ...


@dataclass
class LegacyPartitionPlanProfilePinnedGuardRule:
    limit: int

    def check(self, item: LegacyPartitionPlanProfile) -> list[str]:
        if item.pinned and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyPartitionPlanProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyPartitionPlanProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class LegacyPartitionPlanProfileLabelLengthRule:
    max_length: int

    def check(self, item: LegacyPartitionPlanProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPartitionPlanProfilePhoneLengthRule:
    max_length: int

    def check(self, item: LegacyPartitionPlanProfile) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPartitionPlanProfileValidator:
    """Runs every rule of a legacy partition plan profile."""

    rules: list[LegacyPartitionPlanProfileRule]

    def validate(self, item: LegacyPartitionPlanProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPartitionPlanProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPartitionPlanProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_partition_plan_profile_validator() -> LegacyPartitionPlanProfileValidator:
    return LegacyPartitionPlanProfileValidator(
        rules=[LegacyPartitionPlanProfilePinnedGuardRule(limit=1000), LegacyPartitionPlanProfileAllowedCodeRule(allowed=["scheduled", "capped", "global"]), LegacyPartitionPlanProfileLabelLengthRule(max_length=3600), LegacyPartitionPlanProfilePhoneLengthRule(max_length=86400)],
    )


class LegacyPartitionPlanProfileStore(Protocol):
    """Keeps legacy partition plan profiles by code."""

    def find(self, code: str) -> LegacyPartitionPlanProfile | None: ...

    def save(self, item: LegacyPartitionPlanProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyPartitionPlanProfile]: ...


@dataclass
class MemoryLegacyPartitionPlanProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyPartitionPlanProfile]
    order: list[str]

    def find(self, code: str) -> LegacyPartitionPlanProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyPartitionPlanProfile) -> None:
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

    def list(self) -> list[LegacyPartitionPlanProfile]:
        out: list[LegacyPartitionPlanProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_partition_plan_profile_store() -> LegacyPartitionPlanProfileStore:
    return MemoryLegacyPartitionPlanProfileStore(items={}, order=[])


@dataclass
class CachedLegacyPartitionPlanProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyPartitionPlanProfileStore
    entries: dict[str, LegacyPartitionPlanProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyPartitionPlanProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyPartitionPlanProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyPartitionPlanProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyPartitionPlanProfile]:
        return self.inner.list()


def new_cached_legacy_partition_plan_profile_store(
    inner: MemoryLegacyPartitionPlanProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacyPartitionPlanProfileStore:
    return CachedLegacyPartitionPlanProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyPartitionPlanProfileQuery:
    """Selects legacy partition plan profiles. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyPartitionPlanProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyPartitionPlanProfile]) -> list[LegacyPartitionPlanProfile]:
        matched: list[LegacyPartitionPlanProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_partition_plan_profiles(
    store: LegacyPartitionPlanProfileStore,
    query: LegacyPartitionPlanProfileQuery,
) -> list[LegacyPartitionPlanProfile]:
    return query.apply(store.list())


class LegacyPartitionPlanProfileModifier(Protocol):
    """One step of the legacy partition plan profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPartitionPlanProfile, value: float) -> float: ...


@dataclass
class LabelLegacyPartitionPlanProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyPartitionPlanProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyPartitionPlanProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyPartitionPlanProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyPartitionPlanProfileDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: LegacyPartitionPlanProfile, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class LegacyPartitionPlanProfileEngine:
    """Runs the legacy partition plan profile steps in order and keeps a trace of each."""

    steps: list[LegacyPartitionPlanProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyPartitionPlanProfile) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[LegacyPartitionPlanProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_partition_plan_profile_engine() -> LegacyPartitionPlanProfileEngine:
    return LegacyPartitionPlanProfileEngine(
        steps=[LabelLegacyPartitionPlanProfileAdjuster(factors={"east": 1.34}), MinimumLegacyPartitionPlanProfileAdjuster(minimum=5.2), LegacyPartitionPlanProfileDurationMinutesOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=0.1,
        ceiling=87588.2,
    )


@dataclass
class LegacyPartitionPlanProfileView:
    """How screens and exports show a legacy partition plan profile."""

    code: str
    label_text: str
    pinned: str
    phone: str
    duration_minutes: str
    priority_text: str
    status_label: str


def to_legacy_partition_plan_profile_view(item: LegacyPartitionPlanProfile) -> LegacyPartitionPlanProfileView:
    return LegacyPartitionPlanProfileView(
        code=truncate(item.code, 80),
        label_text=item.label,
        pinned=f"{item.pinned}",
        phone=item.phone,
        duration_minutes=str(item.duration_minutes),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_partition_plan_profile_views(
    items: list[LegacyPartitionPlanProfile],
) -> list[LegacyPartitionPlanProfileView]:
    views: list[LegacyPartitionPlanProfileView] = []
    for item in items:
        views.append(to_legacy_partition_plan_profile_view(item))
    return views


def sum_legacy_partition_plan_profile_view(view: LegacyPartitionPlanProfileView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_priority = int(view.priority_text)
    return float(parsed_duration_minutes) + float(parsed_priority)


@dataclass
class LegacyPartitionPlanProfileManager:
    """Moves legacy partition plan profiles through their life cycle and keeps a journal of what it did."""

    store: LegacyPartitionPlanProfileStore
    validator: LegacyPartitionPlanProfileValidator
    clock: Clock
    journal: list[str]
    engine: LegacyPartitionPlanProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy partition plan profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyPartitionPlanProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy partition plan profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyPartitionPlanProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy partition plan profile {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_partition_plan_profile_manager(
    store: LegacyPartitionPlanProfileStore,
    clock: Clock,
) -> LegacyPartitionPlanProfileManager:
    return LegacyPartitionPlanProfileManager(
        store=store,
        validator=default_legacy_partition_plan_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_partition_plan_profile_engine(),
    )


def normalize_legacy_partition_plan_profile_code(code: str) -> str:
    """Puts a legacy partition plan profile code in its canonical LPPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPPP-"):
        return clean
    return f"LPPP-{clean.replace(' ', '-')}"


def classify_legacy_partition_plan_profile(score: float) -> str:
    """Names the band a legacy partition plan profile score falls in."""
    if score < 20.0:
        return "watch"
    if score < 33.1:
        return "ok"
    if score < 49.7:
        return "medium"
    return "minimal"
