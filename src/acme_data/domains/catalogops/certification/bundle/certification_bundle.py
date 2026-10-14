"""Certification bundles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CertificationBundleStatus(StrEnum):
    """Where a certification bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CertificationBundle:
    """The record of a certification bundle and its current status."""

    code: str
    name: str
    sequence: int
    unit: str
    drift: float
    expires_at: int
    job_id: str
    model_id: str
    status: CertificationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CertificationBundleStatus) -> bool:
        match self.status:
            case CertificationBundleStatus.IDLE:
                match next_:
                    case CertificationBundleStatus.READY:
                        return True
                return False
            case CertificationBundleStatus.WARMING:
                return next_ == CertificationBundleStatus.READY
            case CertificationBundleStatus.READY:
                return next_ == CertificationBundleStatus.DRAINING
            case CertificationBundleStatus.DRAINING:
                match next_:
                    case CertificationBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'certification bundle'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.sequence) * float(self.expires_at), 2)

    def copy(self) -> CertificationBundle:
        return CertificationBundle(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            unit=self.unit,
            drift=self.drift,
            expires_at=self.expires_at,
            job_id=self.job_id,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_certification_bundle(code: str, name: str) -> CertificationBundle:
    """Starts a certification bundle in status idle."""
    return CertificationBundle(
        code=code,
        name=name,
        sequence=0,
        unit="",
        drift=0.0,
        expires_at=0,
        job_id="",
        model_id="",
        status=CertificationBundleStatus.IDLE,
    )


class CertificationBundleRule(Protocol):
    """A rule a certification bundle must pass. Check returns its problems, or none."""

    def check(self, item: CertificationBundle) -> list[str]: ...


@dataclass
class CertificationBundleJobIdLengthRule:
    max_length: int

    def check(self, item: CertificationBundle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationBundleCodeLengthRule:
    max_length: int

    def check(self, item: CertificationBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationBundleUnitLengthRule:
    max_length: int

    def check(self, item: CertificationBundle) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationBundleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CertificationBundle) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationBundleValidator:
    """Runs every rule of a certification bundle."""

    rules: list[CertificationBundleRule]

    def validate(self, item: CertificationBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_bundle_validator() -> CertificationBundleValidator:
    return CertificationBundleValidator(
        rules=[CertificationBundleJobIdLengthRule(max_length=120), CertificationBundleCodeLengthRule(max_length=3600), CertificationBundleUnitLengthRule(max_length=1000), CertificationBundleExpiresAtRangeRule(min=80, max=1000)],
    )


class CertificationBundleStore(Protocol):
    """Keeps certification bundles by code."""

    def find(self, code: str) -> CertificationBundle | None: ...

    def save(self, item: CertificationBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationBundle]: ...


@dataclass
class MemoryCertificationBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationBundle]
    order: list[str]

    def find(self, code: str) -> CertificationBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationBundle) -> None:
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

    def list(self) -> list[CertificationBundle]:
        out: list[CertificationBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_bundle_store() -> CertificationBundleStore:
    return MemoryCertificationBundleStore(items={}, order=[])


@dataclass
class CachedCertificationBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationBundleStore
    entries: dict[str, CertificationBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationBundle]:
        return self.inner.list()


def new_cached_certification_bundle_store(
    inner: MemoryCertificationBundleStore,
    ttl: int,
    clock: Clock,
) -> CertificationBundleStore:
    return CachedCertificationBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationBundleQuery:
    """Selects certification bundles. Empty fields match all."""

    unit: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationBundle]) -> list[CertificationBundle]:
        matched: list[CertificationBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_bundles(
    store: CertificationBundleStore,
    query: CertificationBundleQuery,
) -> list[CertificationBundle]:
    return query.apply(store.list())


class CertificationBundleModifier(Protocol):
    """One step of the certification bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationBundle, value: float) -> float: ...


@dataclass
class TieredCertificationBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCertificationBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCertificationBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationBundleEngine:
    """Runs the certification bundle steps in order and keeps a trace of each."""

    steps: list[CertificationBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationBundle) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_bundle_engine() -> CertificationBundleEngine:
    return CertificationBundleEngine(
        steps=[TieredCertificationBundleAdjuster(bounds=[2604.0, 2623.0, 7049.0], rates=[0.87, 1.05, 1.14]), MinimumCertificationBundleAdjuster(minimum=4.8), RoundingCertificationBundleAdjuster(step=5.0)],
        trace=[],
        floor=4.6,
        ceiling=75220.8,
    )


@dataclass
class CertificationBundleWorkflow:
    """Moves certification bundles through their life cycle and keeps a journal of what it did."""

    store: CertificationBundleStore
    validator: CertificationBundleValidator
    clock: Clock
    journal: list[str]
    engine: CertificationBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationBundleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationBundleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_certification_bundle_workflow(store: CertificationBundleStore, clock: Clock) -> CertificationBundleWorkflow:
    return CertificationBundleWorkflow(
        store=store,
        validator=default_certification_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_bundle_engine(),
    )


def merge_certification_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_certification_bundle(score: float) -> str:
    """Names the band a certification bundle score falls in."""
    if score < 32.0:
        return "watch"
    if score < 44.3:
        return "high"
    if score < 51.0:
        return "critical"
    if score < 84.4:
        return "medium"
    return "minimal"


def certification_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
