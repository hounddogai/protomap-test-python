"""Guardrail records: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.tier.primary_exposure_tier import (
    PrimaryExposureTier,
    normalize_primary_exposure_tier_code,
)
from acme_data.domains.experimentation.metric.cycle.metric_cycle import MetricCycle, metric_cycle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GuardrailRecordStatus(StrEnum):
    """Where a guardrail record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GuardrailRecord:
    """A guardrail record. Its code is unique within a tenant."""

    code: str
    name: str
    channel: str
    window_days: int
    limit: int
    locale: str
    segment: str
    feature_name: str
    ends_at: int
    amount: float
    status: GuardrailRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GuardrailRecordStatus) -> bool:
        match self.status:
            case GuardrailRecordStatus.IDLE:
                match next_:
                    case GuardrailRecordStatus.READY | GuardrailRecordStatus.DRAINING:
                        return True
                return False
            case GuardrailRecordStatus.WARMING:
                match next_:
                    case GuardrailRecordStatus.STOPPED:
                        return True
                return False
            case GuardrailRecordStatus.READY:
                return next_ == GuardrailRecordStatus.STOPPED
            case GuardrailRecordStatus.DRAINING:
                return next_ == GuardrailRecordStatus.STOPPED
        return False

    def move_to(self, next_: GuardrailRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(self.amount * float(self.ends_at), 2)

    def copy(self) -> GuardrailRecord:
        return GuardrailRecord(
            code=self.code,
            name=self.name,
            channel=self.channel,
            window_days=self.window_days,
            limit=self.limit,
            locale=self.locale,
            segment=self.segment,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_guardrail_record(code: str, name: str) -> GuardrailRecord:
    """Starts a guardrail record in status idle."""
    return GuardrailRecord(
        code=code,
        name=name,
        channel="",
        window_days=0,
        limit=0,
        locale="",
        segment="",
        feature_name="",
        ends_at=0,
        amount=0.0,
        status=GuardrailRecordStatus.IDLE,
    )


class GuardrailRecordRule(Protocol):
    """A rule a guardrail record must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailRecord) -> list[str]: ...


@dataclass
class GuardrailRecordWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailRecord) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class GuardrailRecordRequiredLocaleRule:
    message: str

    def check(self, item: GuardrailRecord) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailRecordLimitRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailRecord) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailRecordValidator:
    """Runs every rule of a guardrail record."""

    rules: list[GuardrailRecordRule]

    def validate(self, item: GuardrailRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_record_validator() -> GuardrailRecordValidator:
    return GuardrailRecordValidator(
        rules=[GuardrailRecordWindowDaysRangeRule(min=64, max=3600), GuardrailRecordRequiredLocaleRule(message="guardrail record needs a value"), GuardrailRecordLimitRangeRule(min=120, max=86400)],
    )


class GuardrailRecordStore(Protocol):
    """Keeps guardrail records by code."""

    def find(self, code: str) -> GuardrailRecord | None: ...

    def save(self, item: GuardrailRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailRecord]: ...


@dataclass
class MemoryGuardrailRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailRecord]
    order: list[str]

    def find(self, code: str) -> GuardrailRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailRecord) -> None:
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

    def list(self) -> list[GuardrailRecord]:
        out: list[GuardrailRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_record_store() -> GuardrailRecordStore:
    return MemoryGuardrailRecordStore(items={}, order=[])


@dataclass
class CachedGuardrailRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailRecordStore
    entries: dict[str, GuardrailRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailRecord]:
        return self.inner.list()


def new_cached_guardrail_record_store(
    inner: MemoryGuardrailRecordStore,
    ttl: int,
    clock: Clock,
) -> GuardrailRecordStore:
    return CachedGuardrailRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailRecordQuery:
    """Selects guardrail records. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailRecord]) -> list[GuardrailRecord]:
        matched: list[GuardrailRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_records(store: GuardrailRecordStore, query: GuardrailRecordQuery) -> list[GuardrailRecord]:
    return query.apply(store.list())


class GuardrailRecordModifier(Protocol):
    """One step of the guardrail record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailRecord, value: float) -> float: ...


@dataclass
class CapGuardrailRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGuardrailRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGuardrailRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelGuardrailRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GuardrailRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GuardrailRecordEngine:
    """Runs the guardrail record steps in order and keeps a trace of each."""

    steps: list[GuardrailRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GuardrailRecord) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[GuardrailRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_guardrail_record_engine() -> GuardrailRecordEngine:
    return GuardrailRecordEngine(
        steps=[CapGuardrailRecordAdjuster(cap=13619.0), RoundingGuardrailRecordAdjuster(step=0.5), PercentGuardrailRecordAdjuster(percent=-20.5), ChannelGuardrailRecordAdjuster(factors={"retail": 1.23, "west": 1.03, "east": 1.2})],
        trace=[],
        floor=2.0,
        ceiling=73100.6,
    )


@dataclass
class GuardrailRecordManager:
    """Moves guardrail records through their life cycle and keeps a journal of what it did."""

    store: GuardrailRecordStore
    validator: GuardrailRecordValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail record {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_guardrail_record_manager(store: GuardrailRecordStore, clock: Clock) -> GuardrailRecordManager:
    return GuardrailRecordManager(
        store=store,
        validator=default_guardrail_record_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_record_engine(),
    )


def guardrail_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_guardrail_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_guardrail_record_code(code: str) -> str:
    """Puts a guardrail record code in its canonical GR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GR-"):
        return clean
    return f"GR-{clean.replace(' ', '-')}"


def probe_guardrail_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_cycles_for_record(items: list[MetricCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_guardrail_records_from_cycle(items: list[MetricCycle]) -> list[GuardrailRecord]:
    out: list[GuardrailRecord] = []
    for item in items:
        derived = new_guardrail_record(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_guardrail_record(item: GuardrailRecord) -> str:
    return metric_cycle_bucket(item.net_load())


def summarize_primary_exposure_tiers_for_record(items: list[PrimaryExposureTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_guardrail_records_from_tier(items: list[PrimaryExposureTier]) -> list[GuardrailRecord]:
    out: list[GuardrailRecord] = []
    for item in items:
        derived = new_guardrail_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_guardrail_record(item: GuardrailRecord) -> str:
    return normalize_primary_exposure_tier_code(item.code)
