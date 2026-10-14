"""Tiered profile thresholds: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_bundle.quarantine_score import QuarantineScore
from acme_data.domains.quality.quarantine.quarantine_bundle.weighted_quarantine_segment import (
    classify_weighted_quarantine_segment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class TieredProfileThresholdStatus(StrEnum):
    """Where a tiered profile threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredProfileThreshold:
    """A tiered profile threshold. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    score: float
    contact_email: str
    feature_name: str
    sequence: int
    approved: bool
    threshold: float
    phone: str
    channel: str
    status: TieredProfileThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredProfileThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredProfileThresholdStatus) -> bool:
        match self.status:
            case TieredProfileThresholdStatus.CREATED:
                return next_ == TieredProfileThresholdStatus.VALIDATED or next_ == TieredProfileThresholdStatus.RETIRED
            case TieredProfileThresholdStatus.VALIDATED:
                match next_:
                    case TieredProfileThresholdStatus.RETIRED:
                        return True
                return False
            case TieredProfileThresholdStatus.PUBLISHED:
                match next_:
                    case TieredProfileThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredProfileThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered profile threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(self.threshold + float(self.version), 2)

    def copy(self) -> TieredProfileThreshold:
        return TieredProfileThreshold(
            code=self.code,
            label=self.label,
            version=self.version,
            score=self.score,
            contact_email=self.contact_email,
            feature_name=self.feature_name,
            sequence=self.sequence,
            approved=self.approved,
            threshold=self.threshold,
            phone=self.phone,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_profile_threshold(code: str, label: str) -> TieredProfileThreshold:
    """Starts a tiered profile threshold in status created."""
    return TieredProfileThreshold(
        code=code,
        label=label,
        version=0,
        score=0.0,
        contact_email="",
        feature_name="",
        sequence=0,
        approved=False,
        threshold=0.0,
        phone="",
        channel="",
        status=TieredProfileThresholdStatus.CREATED,
    )


class TieredProfileThresholdRule(Protocol):
    """A rule a tiered profile threshold must pass. Check returns its problems, or none."""

    def check(self, item: TieredProfileThreshold) -> list[str]: ...


@dataclass
class TieredProfileThresholdContactEmailLengthRule:
    max_length: int

    def check(self, item: TieredProfileThreshold) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileThresholdApprovedGuardRule:
    limit: int

    def check(self, item: TieredProfileThreshold) -> list[str]:
        if item.approved and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredProfileThresholdThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredProfileThreshold) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TieredProfileThresholdRequiredCodeRule:
    message: str

    def check(self, item: TieredProfileThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredProfileThresholdLabelLengthRule:
    max_length: int

    def check(self, item: TieredProfileThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileThresholdFeatureNameLengthRule:
    max_length: int

    def check(self, item: TieredProfileThreshold) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileThresholdValidator:
    """Runs every rule of a tiered profile threshold."""

    rules: list[TieredProfileThresholdRule]

    def validate(self, item: TieredProfileThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredProfileThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredProfileThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_profile_threshold_validator() -> TieredProfileThresholdValidator:
    return TieredProfileThresholdValidator(
        rules=[TieredProfileThresholdContactEmailLengthRule(max_length=1000), TieredProfileThresholdApprovedGuardRule(limit=86400), TieredProfileThresholdThresholdRangeRule(min=1.2, max=1487.0), TieredProfileThresholdRequiredCodeRule(message="tiered profile threshold needs this field"), TieredProfileThresholdLabelLengthRule(max_length=64), TieredProfileThresholdFeatureNameLengthRule(max_length=32)],
    )


class TieredProfileThresholdStore(Protocol):
    """Keeps tiered profile thresholds by code."""

    def find(self, code: str) -> TieredProfileThreshold | None: ...

    def save(self, item: TieredProfileThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredProfileThreshold]: ...


@dataclass
class MemoryTieredProfileThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredProfileThreshold]
    order: list[str]

    def find(self, code: str) -> TieredProfileThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredProfileThreshold) -> None:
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

    def list(self) -> list[TieredProfileThreshold]:
        out: list[TieredProfileThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_profile_threshold_store() -> TieredProfileThresholdStore:
    return MemoryTieredProfileThresholdStore(items={}, order=[])


@dataclass
class CachedTieredProfileThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredProfileThresholdStore
    entries: dict[str, TieredProfileThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredProfileThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredProfileThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredProfileThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredProfileThreshold]:
        return self.inner.list()


def new_cached_tiered_profile_threshold_store(
    inner: MemoryTieredProfileThresholdStore,
    ttl: int,
    clock: Clock,
) -> TieredProfileThresholdStore:
    return CachedTieredProfileThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredProfileThresholdQuery:
    """Selects tiered profile thresholds. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredProfileThreshold) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredProfileThreshold]) -> list[TieredProfileThreshold]:
        matched: list[TieredProfileThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_profile_thresholds(
    store: TieredProfileThresholdStore,
    query: TieredProfileThresholdQuery,
) -> list[TieredProfileThreshold]:
    return query.apply(store.list())


class TieredProfileThresholdStep(Protocol):
    """One step of the tiered profile threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredProfileThreshold, value: float) -> float: ...


@dataclass
class FlaggedTieredProfileThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredProfileThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredProfileThresholdThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: TieredProfileThreshold, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class CapTieredProfileThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredProfileThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredProfileThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredProfileThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredProfileThresholdEngine:
    """Runs the tiered profile threshold steps in order and keeps a trace of each."""

    steps: list[TieredProfileThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredProfileThreshold) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredProfileThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_profile_threshold_engine(flags: Registry) -> TieredProfileThresholdEngine:
    return TieredProfileThresholdEngine(
        steps=[FlaggedTieredProfileThresholdAdjuster(flags=flags, flag="tiered-profile-threshold-adaptive", percent=-6.4), TieredProfileThresholdThresholdOffsetAdjuster(weight=1.4), CapTieredProfileThresholdAdjuster(cap=17660.0), TieredTieredProfileThresholdAdjuster(bounds=[1147.0, 3178.0, 5880.0], rates=[1.0, 0.86, 1.2])],
        trace=[],
        floor=1.7,
        ceiling=32759.3,
    )


def tiered_profile_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_profile_threshold_code(code: str) -> str:
    """Puts a tiered profile threshold code in its canonical TPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPT-"):
        return clean
    return f"TPT-{clean.replace(' ', '-')}"


def classify_tiered_profile_threshold(score: float) -> str:
    """Names the band a tiered profile threshold score falls in."""
    if score < 18.0:
        return "minimal"
    if score < 33.3:
        return "ok"
    if score < 97.9:
        return "critical"
    return "watch"


def summarize_quarantine_scores_for_threshold(items: list[QuarantineScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_tiered_profile_thresholds_from_score(items: list[QuarantineScore]) -> list[TieredProfileThreshold]:
    out: list[TieredProfileThreshold] = []
    for item in items:
        derived = new_tiered_profile_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_tiered_profile_threshold(item: TieredProfileThreshold) -> str:
    return classify_weighted_quarantine_segment(item.net_load())
