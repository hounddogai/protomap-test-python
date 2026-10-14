"""Scheduled certification profiles: the record, its validation rules, stores, calculation, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.batched_classification_metric import (
    classify_batched_classification_metric,
)
from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.fallback_classification_checkpoint import (
    FallbackClassificationCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCertificationProfileStatus(StrEnum):
    """Where a scheduled certification profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledCertificationProfile:
    """One scheduled certification profile, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    updated_at: int
    threshold: float
    discount: float
    notes: str
    currency: str
    attributes: dict[str, str]
    created_at: int
    bytes_scanned: int
    status: ScheduledCertificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCertificationProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCertificationProfileStatus) -> bool:
        match self.status:
            case ScheduledCertificationProfileStatus.NEW:
                return next_ == ScheduledCertificationProfileStatus.QUEUED
            case ScheduledCertificationProfileStatus.QUEUED:
                return next_ == ScheduledCertificationProfileStatus.DONE or next_ == ScheduledCertificationProfileStatus.FAILED
            case ScheduledCertificationProfileStatus.RUNNING:
                return next_ == ScheduledCertificationProfileStatus.FAILED
            case ScheduledCertificationProfileStatus.DONE:
                return next_ == ScheduledCertificationProfileStatus.FAILED
        return False

    def move_to(self, next_: ScheduledCertificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled certification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.created_at) + float(self.updated_at), 2)

    def copy(self) -> ScheduledCertificationProfile:
        return ScheduledCertificationProfile(
            code=self.code,
            label=self.label,
            unit=self.unit,
            updated_at=self.updated_at,
            threshold=self.threshold,
            discount=self.discount,
            notes=self.notes,
            currency=self.currency,
            attributes=self.attributes,
            created_at=self.created_at,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_certification_profile(code: str, label: str) -> ScheduledCertificationProfile:
    """Starts a scheduled certification profile in status new."""
    return ScheduledCertificationProfile(
        code=code,
        label=label,
        unit="",
        updated_at=0,
        threshold=0.0,
        discount=0.0,
        notes="",
        currency="",
        attributes={},
        created_at=0,
        bytes_scanned=0,
        status=ScheduledCertificationProfileStatus.NEW,
    )


class ScheduledCertificationProfileRule(Protocol):
    """A rule a scheduled certification profile must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCertificationProfile) -> list[str]: ...


@dataclass
class ScheduledCertificationProfileRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCertificationProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationProfileThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCertificationProfile) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCertificationProfileRequiredNotesRule:
    message: str

    def check(self, item: ScheduledCertificationProfile) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationProfileCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCertificationProfile) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCertificationProfileCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCertificationProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCertificationProfileValidator:
    """Runs every rule of a scheduled certification profile."""

    rules: list[ScheduledCertificationProfileRule]

    def validate(self, item: ScheduledCertificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCertificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCertificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_certification_profile_validator() -> ScheduledCertificationProfileValidator:
    return ScheduledCertificationProfileValidator(
        rules=[ScheduledCertificationProfileRequiredCodeRule(message="scheduled certification profile needs this field"), ScheduledCertificationProfileThresholdRangeRule(min=8.3, max=4971.4), ScheduledCertificationProfileRequiredNotesRule(message="scheduled certification profile needs a value"), ScheduledCertificationProfileCreatedAtRangeRule(min=16, max=3600), ScheduledCertificationProfileCodeLengthRule(max_length=120)],
    )


class ScheduledCertificationProfileStore(Protocol):
    """Keeps scheduled certification profiles by code."""

    def find(self, code: str) -> ScheduledCertificationProfile | None: ...

    def save(self, item: ScheduledCertificationProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCertificationProfile]: ...


@dataclass
class MemoryScheduledCertificationProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCertificationProfile]
    order: list[str]

    def find(self, code: str) -> ScheduledCertificationProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCertificationProfile) -> None:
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

    def list(self) -> list[ScheduledCertificationProfile]:
        out: list[ScheduledCertificationProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_certification_profile_store() -> ScheduledCertificationProfileStore:
    return MemoryScheduledCertificationProfileStore(items={}, order=[])


@dataclass
class CachedScheduledCertificationProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCertificationProfileStore
    entries: dict[str, ScheduledCertificationProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCertificationProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCertificationProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCertificationProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCertificationProfile]:
        return self.inner.list()


def new_cached_scheduled_certification_profile_store(
    inner: MemoryScheduledCertificationProfileStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCertificationProfileStore:
    return CachedScheduledCertificationProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCertificationProfileQuery:
    """Selects scheduled certification profiles. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCertificationProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCertificationProfile]) -> list[ScheduledCertificationProfile]:
        matched: list[ScheduledCertificationProfile] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_certification_profiles(
    store: ScheduledCertificationProfileStore,
    query: ScheduledCertificationProfileQuery,
) -> list[ScheduledCertificationProfile]:
    return query.apply(store.list())


class ScheduledCertificationProfileFactor(Protocol):
    """One step of the scheduled certification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCertificationProfile, value: float) -> float: ...


@dataclass
class UnitScheduledCertificationProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduledCertificationProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledCertificationProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCertificationProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledCertificationProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCertificationProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledCertificationProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCertificationProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledCertificationProfileEngine:
    """Runs the scheduled certification profile steps in order and keeps a trace of each."""

    steps: list[ScheduledCertificationProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledCertificationProfile) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCertificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_certification_profile_engine(flags: Registry) -> ScheduledCertificationProfileEngine:
    return ScheduledCertificationProfileEngine(
        steps=[UnitScheduledCertificationProfileAdjuster(factors={"retail": 0.97, "east": 1.19}), FlaggedScheduledCertificationProfileAdjuster(flags=flags, flag="scheduled-certification-profile-scheduled", percent=-2.3), CapScheduledCertificationProfileAdjuster(cap=10337.0), TieredScheduledCertificationProfileAdjuster(bounds=[3868.0, 5764.0, 7664.0, 8949.0], rates=[1.15, 1.08, 0.97, 1.03])],
        trace=[],
        floor=2.8,
        ceiling=26811.3,
    )


@dataclass
class ScheduledCertificationProfileReport:
    """Totals of scheduled certification profiles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_scheduled_certification_profile_report(
    title: str,
    items: list[ScheduledCertificationProfile],
    clock: Clock,
) -> ScheduledCertificationProfileReport:
    groups: dict[str, list[ScheduledCertificationProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCertificationProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ScheduledCertificationProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCertificationProfileDesk:
    """Moves scheduled certification profiles through their life cycle and keeps a journal of what it did."""

    store: ScheduledCertificationProfileStore
    validator: ScheduledCertificationProfileValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledCertificationProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCertificationProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCertificationProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_certification_profile_desk(
    store: ScheduledCertificationProfileStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledCertificationProfileDesk:
    return ScheduledCertificationProfileDesk(
        store=store,
        validator=default_scheduled_certification_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_certification_profile_engine(flags),
    )


def probe_scheduled_certification_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-certification-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_certification_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_scheduled_certification_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_classification_checkpoints_for_profile(
    items: list[FallbackClassificationCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_scheduled_certification_profiles_from_checkpoint(
    items: list[FallbackClassificationCheckpoint],
) -> list[ScheduledCertificationProfile]:
    out: list[ScheduledCertificationProfile] = []
    for item in items:
        derived = new_scheduled_certification_profile(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_scheduled_certification_profile(item: ScheduledCertificationProfile) -> str:
    return classify_batched_classification_metric(item.effective_exposure())
