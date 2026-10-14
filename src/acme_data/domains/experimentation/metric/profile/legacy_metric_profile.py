"""Legacy metric profiles: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.rule.fallback_analysis_threshold import (
    FallbackAnalysisThreshold,
    fallback_analysis_threshold_weight,
)
from acme_data.domains.experimentation.exposure.variance.batched_exposure_record import (
    batched_exposure_record_bucket,
)
from acme_data.domains.experimentation.exposure.variance.default_exposure_score import DefaultExposureScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class LegacyMetricProfileStatus(StrEnum):
    """Where a legacy metric profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyMetricProfile:
    """One legacy metric profile, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    ends_at: int
    row_count: int
    duration_minutes: int
    phone: str
    amount: float
    tags: list[str]
    locale: str
    channel: str
    status: LegacyMetricProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMetricProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyMetricProfileStatus) -> bool:
        match self.status:
            case LegacyMetricProfileStatus.REQUESTED:
                return next_ == LegacyMetricProfileStatus.EXPIRED
            case LegacyMetricProfileStatus.GRANTED:
                match next_:
                    case LegacyMetricProfileStatus.EXPIRED:
                        return True
                return False
            case LegacyMetricProfileStatus.REVOKED:
                match next_:
                    case LegacyMetricProfileStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMetricProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy metric profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.amount, 2)

    def copy(self) -> LegacyMetricProfile:
        return LegacyMetricProfile(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            phone=self.phone,
            amount=self.amount,
            tags=self.tags,
            locale=self.locale,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_metric_profile(code: str, name: str) -> LegacyMetricProfile:
    """Starts a legacy metric profile in status requested."""
    return LegacyMetricProfile(
        code=code,
        name=name,
        ceiling=0.0,
        ends_at=0,
        row_count=0,
        duration_minutes=0,
        phone="",
        amount=0.0,
        tags=[],
        locale="",
        channel="",
        status=LegacyMetricProfileStatus.REQUESTED,
    )


class LegacyMetricProfileRule(Protocol):
    """A rule a legacy metric profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMetricProfile) -> list[str]: ...


@dataclass
class LegacyMetricProfileRequiredCodeRule:
    message: str

    def check(self, item: LegacyMetricProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricProfileCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMetricProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMetricProfile) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LegacyMetricProfileRequiredLocaleRule:
    message: str

    def check(self, item: LegacyMetricProfile) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricProfileLocaleLengthRule:
    max_length: int

    def check(self, item: LegacyMetricProfile) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricProfileValidator:
    """Runs every rule of a legacy metric profile."""

    rules: list[LegacyMetricProfileRule]

    def validate(self, item: LegacyMetricProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMetricProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMetricProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_metric_profile_validator() -> LegacyMetricProfileValidator:
    return LegacyMetricProfileValidator(
        rules=[LegacyMetricProfileRequiredCodeRule(message="legacy metric profile needs a value"), LegacyMetricProfileCodeLengthRule(max_length=255), LegacyMetricProfileRowCountRangeRule(min=3600, max=3600), LegacyMetricProfileRequiredLocaleRule(message="legacy metric profile needs an entry"), LegacyMetricProfileLocaleLengthRule(max_length=32)],
    )


class LegacyMetricProfileStore(Protocol):
    """Keeps legacy metric profiles by code."""

    def find(self, code: str) -> LegacyMetricProfile | None: ...

    def save(self, item: LegacyMetricProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMetricProfile]: ...


@dataclass
class MemoryLegacyMetricProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMetricProfile]
    order: list[str]

    def find(self, code: str) -> LegacyMetricProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMetricProfile) -> None:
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

    def list(self) -> list[LegacyMetricProfile]:
        out: list[LegacyMetricProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_metric_profile_store() -> LegacyMetricProfileStore:
    return MemoryLegacyMetricProfileStore(items={}, order=[])


@dataclass
class CachedLegacyMetricProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMetricProfileStore
    entries: dict[str, LegacyMetricProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMetricProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMetricProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMetricProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMetricProfile]:
        return self.inner.list()


def new_cached_legacy_metric_profile_store(
    inner: MemoryLegacyMetricProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacyMetricProfileStore:
    return CachedLegacyMetricProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMetricProfileQuery:
    """Selects legacy metric profiles. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMetricProfile) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMetricProfile]) -> list[LegacyMetricProfile]:
        matched: list[LegacyMetricProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_metric_profiles(
    store: LegacyMetricProfileStore,
    query: LegacyMetricProfileQuery,
) -> list[LegacyMetricProfile]:
    return query.apply(store.list())


class LegacyMetricProfileAdjuster(Protocol):
    """One step of the legacy metric profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMetricProfile, value: float) -> float: ...


@dataclass
class LegacyMetricProfileAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: LegacyMetricProfile, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredLegacyMetricProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyMetricProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyMetricProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMetricProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyMetricProfileEngine:
    """Runs the legacy metric profile steps in order and keeps a trace of each."""

    steps: list[LegacyMetricProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyMetricProfile) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LegacyMetricProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_metric_profile_engine() -> LegacyMetricProfileEngine:
    return LegacyMetricProfileEngine(
        steps=[LegacyMetricProfileAmountOffsetAdjuster(weight=1.67), TieredLegacyMetricProfileAdjuster(bounds=[2969.0, 5228.0, 9339.0], rates=[1.01, 1.1, 1.19]), CapLegacyMetricProfileAdjuster(cap=44267.0)],
        trace=[],
        floor=2.3,
        ceiling=4066.3,
    )


@dataclass
class LegacyMetricProfileService:
    """Moves legacy metric profiles through their life cycle and keeps a journal of what it did."""

    store: LegacyMetricProfileStore
    validator: LegacyMetricProfileValidator
    clock: Clock
    journal: list[str]
    engine: LegacyMetricProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMetricProfileStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMetricProfileStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy metric profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_metric_profile_service(store: LegacyMetricProfileStore, clock: Clock) -> LegacyMetricProfileService:
    return LegacyMetricProfileService(
        store=store,
        validator=default_legacy_metric_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_metric_profile_engine(),
    )


def classify_legacy_metric_profile(score: float) -> str:
    """Names the band a legacy metric profile score falls in."""
    if score < 7.4:
        return "elevated"
    if score < 12.1:
        return "high"
    if score < 87.9:
        return "medium"
    return "ok"


def merge_legacy_metric_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_metric_profile_code(code: str) -> str:
    """Puts a legacy metric profile code in its canonical LMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMP-"):
        return clean
    return f"LMP-{clean.replace(' ', '-')}"


def legacy_metric_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_default_exposure_scores_for_profile(items: list[DefaultExposureScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_legacy_metric_profiles_from_score(items: list[DefaultExposureScore]) -> list[LegacyMetricProfile]:
    out: list[LegacyMetricProfile] = []
    for item in items:
        derived = new_legacy_metric_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_legacy_metric_profile(item: LegacyMetricProfile) -> str:
    return batched_exposure_record_bucket(item.projected_exposure())


def summarize_fallback_analysis_thresholds_for_profile(items: list[FallbackAnalysisThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_metric_profiles_from_threshold(
    items: list[FallbackAnalysisThreshold],
) -> list[LegacyMetricProfile]:
    out: list[LegacyMetricProfile] = []
    for item in items:
        derived = new_legacy_metric_profile(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_legacy_metric_profile(item: LegacyMetricProfile) -> float:
    return fallback_analysis_threshold_weight(2, True)
