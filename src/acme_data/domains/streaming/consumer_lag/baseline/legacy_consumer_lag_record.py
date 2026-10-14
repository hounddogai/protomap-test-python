"""Legacy consumer lag records: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.threshold.dead_letter_threshold import (
    DeadLetterThreshold,
    dead_letter_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyConsumerLagRecordStatus(StrEnum):
    """Where a legacy consumer lag record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyConsumerLagRecord:
    """A legacy consumer lag record as the consumer lag team keeps it."""

    code: str
    label: str
    accuracy: float
    maximum: float
    timezone: str
    starts_at: int
    expires_at: int
    status: LegacyConsumerLagRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsumerLagRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsumerLagRecordStatus) -> bool:
        match self.status:
            case LegacyConsumerLagRecordStatus.DRAFT:
                return next_ == LegacyConsumerLagRecordStatus.PENDING or next_ == LegacyConsumerLagRecordStatus.SUSPENDED
            case LegacyConsumerLagRecordStatus.PENDING:
                match next_:
                    case LegacyConsumerLagRecordStatus.CLOSED:
                        return True
                return False
            case LegacyConsumerLagRecordStatus.ACTIVE:
                return next_ == LegacyConsumerLagRecordStatus.SUSPENDED or next_ == LegacyConsumerLagRecordStatus.CLOSED
            case LegacyConsumerLagRecordStatus.SUSPENDED:
                return next_ == LegacyConsumerLagRecordStatus.CLOSED
        return False

    def move_to(self, next_: LegacyConsumerLagRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consumer lag record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.maximum + float(self.expires_at), 2)

    def copy(self) -> LegacyConsumerLagRecord:
        return LegacyConsumerLagRecord(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            maximum=self.maximum,
            timezone=self.timezone,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_consumer_lag_record(code: str, label: str) -> LegacyConsumerLagRecord:
    """Starts a legacy consumer lag record in status draft."""
    return LegacyConsumerLagRecord(
        code=code,
        label=label,
        accuracy=0.0,
        maximum=0.0,
        timezone="",
        starts_at=0,
        expires_at=0,
        status=LegacyConsumerLagRecordStatus.DRAFT,
    )


class LegacyConsumerLagRecordRule(Protocol):
    """A rule a legacy consumer lag record must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsumerLagRecord) -> list[str]: ...


@dataclass
class LegacyConsumerLagRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyConsumerLagRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class LegacyConsumerLagRecordLabelLengthRule:
    max_length: int

    def check(self, item: LegacyConsumerLagRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsumerLagRecordRequiredLabelRule:
    message: str

    def check(self, item: LegacyConsumerLagRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsumerLagRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: LegacyConsumerLagRecord) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class LegacyConsumerLagRecordTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyConsumerLagRecord) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsumerLagRecordValidator:
    """Runs every rule of a legacy consumer lag record."""

    rules: list[LegacyConsumerLagRecordRule]

    def validate(self, item: LegacyConsumerLagRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyConsumerLagRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsumerLagRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consumer_lag_record_validator() -> LegacyConsumerLagRecordValidator:
    return LegacyConsumerLagRecordValidator(
        rules=[LegacyConsumerLagRecordAllowedCodeRule(allowed=["rolling", "lenient", "weighted"]), LegacyConsumerLagRecordLabelLengthRule(max_length=64), LegacyConsumerLagRecordRequiredLabelRule(message="legacy consumer lag record needs a value"), LegacyConsumerLagRecordAccuracyRangeRule(min=2.1, max=780.4), LegacyConsumerLagRecordTimezoneLengthRule(max_length=120)],
    )


class LegacyConsumerLagRecordStore(Protocol):
    """Keeps legacy consumer lag records by code."""

    def find(self, code: str) -> LegacyConsumerLagRecord | None: ...

    def save(self, item: LegacyConsumerLagRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConsumerLagRecord]: ...


@dataclass
class MemoryLegacyConsumerLagRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConsumerLagRecord]
    order: list[str]

    def find(self, code: str) -> LegacyConsumerLagRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConsumerLagRecord) -> None:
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

    def list(self) -> list[LegacyConsumerLagRecord]:
        out: list[LegacyConsumerLagRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_consumer_lag_record_store() -> LegacyConsumerLagRecordStore:
    return MemoryLegacyConsumerLagRecordStore(items={}, order=[])


@dataclass
class CachedLegacyConsumerLagRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConsumerLagRecordStore
    entries: dict[str, LegacyConsumerLagRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConsumerLagRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConsumerLagRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConsumerLagRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConsumerLagRecord]:
        return self.inner.list()


def new_cached_legacy_consumer_lag_record_store(
    inner: MemoryLegacyConsumerLagRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyConsumerLagRecordStore:
    return CachedLegacyConsumerLagRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConsumerLagRecordQuery:
    """Selects legacy consumer lag records. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConsumerLagRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConsumerLagRecord]) -> list[LegacyConsumerLagRecord]:
        matched: list[LegacyConsumerLagRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_consumer_lag_records(
    store: LegacyConsumerLagRecordStore,
    query: LegacyConsumerLagRecordQuery,
) -> list[LegacyConsumerLagRecord]:
    return query.apply(store.list())


class LegacyConsumerLagRecordAdjuster(Protocol):
    """One step of the legacy consumer lag record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float: ...


@dataclass
class PercentLegacyConsumerLagRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyConsumerLagRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyConsumerLagRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyConsumerLagRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyConsumerLagRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelLegacyConsumerLagRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyConsumerLagRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyConsumerLagRecordEngine:
    """Runs the legacy consumer lag record steps in order and keeps a trace of each."""

    steps: list[LegacyConsumerLagRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyConsumerLagRecord) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyConsumerLagRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_consumer_lag_record_engine(flags: Registry) -> LegacyConsumerLagRecordEngine:
    return LegacyConsumerLagRecordEngine(
        steps=[PercentLegacyConsumerLagRecordAdjuster(percent=8.6), CapLegacyConsumerLagRecordAdjuster(cap=48263.0), RoundingLegacyConsumerLagRecordAdjuster(step=5.0), TieredLegacyConsumerLagRecordAdjuster(bounds=[4341.0, 8684.0], rates=[0.82, 0.96]), FlaggedLegacyConsumerLagRecordAdjuster(flags=flags, flag="legacy-consumer-lag-record-weighted", percent=-6.0), LabelLegacyConsumerLagRecordAdjuster(factors={"central": 0.71, "west": 0.75, "online": 1.13})],
        trace=[],
        floor=3.6,
        ceiling=68973.7,
    )


@dataclass
class LegacyConsumerLagRecordView:
    """How screens and exports show a legacy consumer lag record."""

    code: str
    label: str
    accuracy: str
    maximum_text: str
    timezone_text: str
    starts_at: str
    expires_at: str
    status_label: str


def to_legacy_consumer_lag_record_view(item: LegacyConsumerLagRecord) -> LegacyConsumerLagRecordView:
    return LegacyConsumerLagRecordView(
        code=item.code,
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        timezone_text=item.timezone,
        starts_at=str(item.starts_at),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_consumer_lag_record_views(items: list[LegacyConsumerLagRecord]) -> list[LegacyConsumerLagRecordView]:
    views: list[LegacyConsumerLagRecordView] = []
    for item in items:
        views.append(to_legacy_consumer_lag_record_view(item))
    return views


def sum_legacy_consumer_lag_record_view(view: LegacyConsumerLagRecordView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_maximum = float(view.maximum_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_accuracy + parsed_maximum + float(parsed_starts_at)


def legacy_consumer_lag_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_consumer_lag_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-consumer-lag-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_consumer_lag_record_code(code: str) -> str:
    """Puts a legacy consumer lag record code in its canonical LCLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCLR-"):
        return clean
    return f"LCLR-{clean.replace(' ', '-')}"


def legacy_consumer_lag_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28799.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28799.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_dead_letter_thresholds_for_record(items: list[DeadLetterThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_legacy_consumer_lag_records_from_threshold(
    items: list[DeadLetterThreshold],
) -> list[LegacyConsumerLagRecord]:
    out: list[LegacyConsumerLagRecord] = []
    for item in items:
        derived = new_legacy_consumer_lag_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_legacy_consumer_lag_record(item: LegacyConsumerLagRecord) -> str:
    return dead_letter_threshold_bucket(item.weighted_exposure())
