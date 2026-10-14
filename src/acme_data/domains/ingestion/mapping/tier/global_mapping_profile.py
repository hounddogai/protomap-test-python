"""Global mapping profiles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.baseline.throttle_rollup import ThrottleRollup, classify_throttle_rollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalMappingProfileStatus(StrEnum):
    """Where a global mapping profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalMappingProfile:
    """The record of a global mapping profile and its current status."""

    code: str
    label: str
    model_id: str
    weight: float
    updated_at: int
    dataset_id: str
    watermark: int
    retries: int
    duration_minutes: int
    checksum: str
    unit: str
    status: GlobalMappingProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingProfileStatus) -> bool:
        match self.status:
            case GlobalMappingProfileStatus.PLANNED:
                match next_:
                    case GlobalMappingProfileStatus.IN_PROGRESS | GlobalMappingProfileStatus.COMPLETED:
                        return True
                return False
            case GlobalMappingProfileStatus.SCHEDULED:
                return next_ == GlobalMappingProfileStatus.IN_PROGRESS or next_ == GlobalMappingProfileStatus.COMPLETED
            case GlobalMappingProfileStatus.IN_PROGRESS:
                match next_:
                    case GlobalMappingProfileStatus.COMPLETED | GlobalMappingProfileStatus.CANCELLED:
                        return True
                return False
            case GlobalMappingProfileStatus.COMPLETED:
                return next_ == GlobalMappingProfileStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalMappingProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(float(self.retries) + float(self.duration_minutes), 2)

    def copy(self) -> GlobalMappingProfile:
        return GlobalMappingProfile(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            weight=self.weight,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            retries=self.retries,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_mapping_profile(code: str, label: str) -> GlobalMappingProfile:
    """Starts a global mapping profile in status planned."""
    return GlobalMappingProfile(
        code=code,
        label=label,
        model_id="",
        weight=0.0,
        updated_at=0,
        dataset_id="",
        watermark=0,
        retries=0,
        duration_minutes=0,
        checksum="",
        unit="",
        status=GlobalMappingProfileStatus.PLANNED,
    )


class GlobalMappingProfileRule(Protocol):
    """A rule a global mapping profile must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMappingProfile) -> list[str]: ...


@dataclass
class GlobalMappingProfileLabelLengthRule:
    max_length: int

    def check(self, item: GlobalMappingProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingProfileRequiredModelIdRule:
    message: str

    def check(self, item: GlobalMappingProfile) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingProfileWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMappingProfile) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class GlobalMappingProfileCodePrefixRule:
    prefix: str

    def check(self, item: GlobalMappingProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalMappingProfileModelIdLengthRule:
    max_length: int

    def check(self, item: GlobalMappingProfile) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingProfileValidator:
    """Runs every rule of a global mapping profile."""

    rules: list[GlobalMappingProfileRule]

    def validate(self, item: GlobalMappingProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalMappingProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMappingProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_mapping_profile_validator() -> GlobalMappingProfileValidator:
    return GlobalMappingProfileValidator(
        rules=[GlobalMappingProfileLabelLengthRule(max_length=64), GlobalMappingProfileRequiredModelIdRule(message="global mapping profile needs this field"), GlobalMappingProfileWatermarkRangeRule(min=80, max=255), GlobalMappingProfileCodePrefixRule(prefix="Q"), GlobalMappingProfileModelIdLengthRule(max_length=3600)],
    )


class GlobalMappingProfileStore(Protocol):
    """Keeps global mapping profiles by code."""

    def find(self, code: str) -> GlobalMappingProfile | None: ...

    def save(self, item: GlobalMappingProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMappingProfile]: ...


@dataclass
class MemoryGlobalMappingProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMappingProfile]
    order: list[str]

    def find(self, code: str) -> GlobalMappingProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMappingProfile) -> None:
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

    def list(self) -> list[GlobalMappingProfile]:
        out: list[GlobalMappingProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_mapping_profile_store() -> GlobalMappingProfileStore:
    return MemoryGlobalMappingProfileStore(items={}, order=[])


@dataclass
class CachedGlobalMappingProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMappingProfileStore
    entries: dict[str, GlobalMappingProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMappingProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMappingProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMappingProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMappingProfile]:
        return self.inner.list()


def new_cached_global_mapping_profile_store(
    inner: MemoryGlobalMappingProfileStore,
    ttl: int,
    clock: Clock,
) -> GlobalMappingProfileStore:
    return CachedGlobalMappingProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMappingProfileQuery:
    """Selects global mapping profiles. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMappingProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMappingProfile]) -> list[GlobalMappingProfile]:
        matched: list[GlobalMappingProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_mapping_profiles(
    store: GlobalMappingProfileStore,
    query: GlobalMappingProfileQuery,
) -> list[GlobalMappingProfile]:
    return query.apply(store.list())


class GlobalMappingProfileStep(Protocol):
    """One step of the global mapping profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMappingProfile, value: float) -> float: ...


@dataclass
class PercentGlobalMappingProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalMappingProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalMappingProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMappingProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalMappingProfileUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: GlobalMappingProfile, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingGlobalMappingProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMappingProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitGlobalMappingProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: GlobalMappingProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalMappingProfileEngine:
    """Runs the global mapping profile steps in order and keeps a trace of each."""

    steps: list[GlobalMappingProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalMappingProfile) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[GlobalMappingProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_mapping_profile_engine() -> GlobalMappingProfileEngine:
    return GlobalMappingProfileEngine(
        steps=[PercentGlobalMappingProfileAdjuster(percent=-23.4), CapGlobalMappingProfileAdjuster(cap=19995.0), GlobalMappingProfileUpdatedAtOffsetAdjuster(weight=1.98), RoundingGlobalMappingProfileAdjuster(step=5.0), UnitGlobalMappingProfileAdjuster(factors={"retail": 1.28})],
        trace=[],
        floor=0.2,
        ceiling=10968.9,
    )


@dataclass
class GlobalMappingProfileView:
    """How screens and exports show a global mapping profile."""

    code: str
    label_text: str
    model_id: str
    weight_text: str
    updated_at: str
    dataset_id: str
    watermark: str
    retries: str
    duration_minutes: str
    checksum: str
    unit: str
    status_label: str


def to_global_mapping_profile_view(item: GlobalMappingProfile) -> GlobalMappingProfileView:
    return GlobalMappingProfileView(
        code=item.code,
        label_text=truncate(item.label, 40),
        model_id=item.model_id,
        weight_text=format(item.weight, ".2f"),
        updated_at=str(item.updated_at),
        dataset_id=item.dataset_id,
        watermark=str(item.watermark),
        retries=str(item.retries),
        duration_minutes=str(item.duration_minutes),
        checksum=truncate(item.checksum, 40),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_global_mapping_profile_views(items: list[GlobalMappingProfile]) -> list[GlobalMappingProfileView]:
    views: list[GlobalMappingProfileView] = []
    for item in items:
        views.append(to_global_mapping_profile_view(item))
    return views


def sum_global_mapping_profile_view(view: GlobalMappingProfileView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_updated_at = int(view.updated_at)
    parsed_watermark = int(view.watermark)
    return parsed_weight + float(parsed_updated_at) + float(parsed_watermark)


@dataclass
class GlobalMappingProfileDesk:
    """Moves global mapping profiles through their life cycle and keeps a journal of what it did."""

    store: GlobalMappingProfileStore
    validator: GlobalMappingProfileValidator
    clock: Clock
    journal: list[str]
    engine: GlobalMappingProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalMappingProfileStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalMappingProfileStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_mapping_profile_desk(store: GlobalMappingProfileStore, clock: Clock) -> GlobalMappingProfileDesk:
    return GlobalMappingProfileDesk(
        store=store,
        validator=default_global_mapping_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_global_mapping_profile_engine(),
    )


def classify_global_mapping_profile(score: float) -> str:
    """Names the band a global mapping profile score falls in."""
    if score < 35.0:
        return "medium"
    if score < 48.1:
        return "elevated"
    if score < 62.7:
        return "low"
    if score < 67.5:
        return "ok"
    return "high"


def merge_global_mapping_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_mapping_profile_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_throttle_rollups_for_profile(items: list[ThrottleRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_mapping_profiles_from_rollup(items: list[ThrottleRollup]) -> list[GlobalMappingProfile]:
    out: list[GlobalMappingProfile] = []
    for item in items:
        derived = new_global_mapping_profile(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_global_mapping_profile(item: GlobalMappingProfile) -> str:
    return classify_throttle_rollup(item.effective_volume())
