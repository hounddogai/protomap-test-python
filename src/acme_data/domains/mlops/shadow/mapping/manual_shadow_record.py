"""Manual shadow records: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_target.adaptive_feature_view_target import (
    adaptive_feature_view_target_weight,
)
from acme_data.domains.mlops.feature_view.view_target.fallback_feature_view_score import FallbackFeatureViewScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualShadowRecordStatus(StrEnum):
    """Where a manual shadow record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualShadowRecord:
    """A manual shadow record. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    reviewer: str
    starts_at: int
    watermark: int
    feature_name: str
    external_ref: str
    tags: list[str]
    row_count: int
    status: ManualShadowRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualShadowRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualShadowRecordStatus) -> bool:
        match self.status:
            case ManualShadowRecordStatus.NEW:
                return next_ == ManualShadowRecordStatus.FAILED
            case ManualShadowRecordStatus.QUEUED:
                match next_:
                    case ManualShadowRecordStatus.DONE | ManualShadowRecordStatus.FAILED:
                        return True
                return False
            case ManualShadowRecordStatus.RUNNING:
                return next_ == ManualShadowRecordStatus.DONE or next_ == ManualShadowRecordStatus.FAILED
            case ManualShadowRecordStatus.DONE:
                return next_ == ManualShadowRecordStatus.FAILED
        return False

    def move_to(self, next_: ManualShadowRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual shadow record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.ends_at) + float(self.row_count), 2)

    def copy(self) -> ManualShadowRecord:
        return ManualShadowRecord(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            watermark=self.watermark,
            feature_name=self.feature_name,
            external_ref=self.external_ref,
            tags=self.tags,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_shadow_record(code: str, name: str) -> ManualShadowRecord:
    """Starts a manual shadow record in status new."""
    return ManualShadowRecord(
        code=code,
        name=name,
        ends_at=0,
        reviewer="",
        starts_at=0,
        watermark=0,
        feature_name="",
        external_ref="",
        tags=[],
        row_count=0,
        status=ManualShadowRecordStatus.NEW,
    )


class ManualShadowRecordRule(Protocol):
    """A rule a manual shadow record must pass. Check returns its problems, or none."""

    def check(self, item: ManualShadowRecord) -> list[str]: ...


@dataclass
class ManualShadowRecordStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualShadowRecord) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualShadowRecordReviewerLengthRule:
    max_length: int

    def check(self, item: ManualShadowRecord) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualShadowRecordEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualShadowRecord) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualShadowRecordValidator:
    """Runs every rule of a manual shadow record."""

    rules: list[ManualShadowRecordRule]

    def validate(self, item: ManualShadowRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualShadowRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualShadowRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_shadow_record_validator() -> ManualShadowRecordValidator:
    return ManualShadowRecordValidator(
        rules=[ManualShadowRecordStartsAtRangeRule(min=64, max=3600), ManualShadowRecordReviewerLengthRule(max_length=1000), ManualShadowRecordEndsAtRangeRule(min=80, max=86400)],
    )


class ManualShadowRecordStore(Protocol):
    """Keeps manual shadow records by code."""

    def find(self, code: str) -> ManualShadowRecord | None: ...

    def save(self, item: ManualShadowRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualShadowRecord]: ...


@dataclass
class MemoryManualShadowRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualShadowRecord]
    order: list[str]

    def find(self, code: str) -> ManualShadowRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualShadowRecord) -> None:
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

    def list(self) -> list[ManualShadowRecord]:
        out: list[ManualShadowRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_shadow_record_store() -> ManualShadowRecordStore:
    return MemoryManualShadowRecordStore(items={}, order=[])


@dataclass
class CachedManualShadowRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualShadowRecordStore
    entries: dict[str, ManualShadowRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualShadowRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualShadowRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualShadowRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualShadowRecord]:
        return self.inner.list()


def new_cached_manual_shadow_record_store(
    inner: MemoryManualShadowRecordStore,
    ttl: int,
    clock: Clock,
) -> ManualShadowRecordStore:
    return CachedManualShadowRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualShadowRecordQuery:
    """Selects manual shadow records. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualShadowRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualShadowRecord]) -> list[ManualShadowRecord]:
        matched: list[ManualShadowRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_shadow_records(
    store: ManualShadowRecordStore,
    query: ManualShadowRecordQuery,
) -> list[ManualShadowRecord]:
    return query.apply(store.list())


class ManualShadowRecordFactor(Protocol):
    """One step of the manual shadow record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualShadowRecord, value: float) -> float: ...


@dataclass
class TieredManualShadowRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualShadowRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameManualShadowRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualShadowRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualShadowRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualShadowRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualShadowRecordEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ManualShadowRecord, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class ManualShadowRecordEngine:
    """Runs the manual shadow record steps in order and keeps a trace of each."""

    steps: list[ManualShadowRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualShadowRecord) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualShadowRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_shadow_record_engine() -> ManualShadowRecordEngine:
    return ManualShadowRecordEngine(
        steps=[TieredManualShadowRecordAdjuster(bounds=[900.0, 9689.0], rates=[0.86, 1.13]), NameManualShadowRecordAdjuster(factors={"retail": 1.11, "east": 1.18}), RoundingManualShadowRecordAdjuster(step=0.1), ManualShadowRecordEndsAtOffsetAdjuster(weight=0.84)],
        trace=[],
        floor=1.7,
        ceiling=97451.6,
    )


@dataclass
class ManualShadowRecordService:
    """Moves manual shadow records through their life cycle and keeps a journal of what it did."""

    store: ManualShadowRecordStore
    validator: ManualShadowRecordValidator
    clock: Clock
    journal: list[str]
    engine: ManualShadowRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual shadow record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualShadowRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual shadow record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualShadowRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual shadow record {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_manual_shadow_record_service(store: ManualShadowRecordStore, clock: Clock) -> ManualShadowRecordService:
    return ManualShadowRecordService(
        store=store,
        validator=default_manual_shadow_record_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_shadow_record_engine(),
    )


def manual_shadow_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97695.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97695.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_shadow_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_manual_shadow_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-shadow-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_shadow_record_code(code: str) -> str:
    """Puts a manual shadow record code in its canonical MSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSR-"):
        return clean
    return f"MSR-{clean.replace(' ', '-')}"


def summarize_fallback_feature_view_scores_for_record(items: list[FallbackFeatureViewScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_manual_shadow_records_from_score(items: list[FallbackFeatureViewScore]) -> list[ManualShadowRecord]:
    out: list[ManualShadowRecord] = []
    for item in items:
        derived = new_manual_shadow_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_manual_shadow_record(item: ManualShadowRecord) -> float:
    return adaptive_feature_view_target_weight(3, True)
