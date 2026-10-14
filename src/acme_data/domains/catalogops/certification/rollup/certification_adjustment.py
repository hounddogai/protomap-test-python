"""Certification adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CertificationAdjustmentStatus(StrEnum):
    """Where a certification adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationAdjustment:
    """A certification adjustment as the certification team keeps it."""

    code: str
    name: str
    weight: float
    version: int
    notes: str
    discount: float
    starts_at: int
    job_id: str
    contact_email: str
    status: CertificationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationAdjustmentStatus) -> bool:
        match self.status:
            case CertificationAdjustmentStatus.OPEN:
                return next_ == CertificationAdjustmentStatus.IN_REVIEW or next_ == CertificationAdjustmentStatus.RESOLVED
            case CertificationAdjustmentStatus.IN_REVIEW:
                match next_:
                    case CertificationAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case CertificationAdjustmentStatus.RESOLVED:
                match next_:
                    case CertificationAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case CertificationAdjustmentStatus.REOPENED:
                match next_:
                    case CertificationAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) + self.discount, 2)

    def copy(self) -> CertificationAdjustment:
        return CertificationAdjustment(
            code=self.code,
            name=self.name,
            weight=self.weight,
            version=self.version,
            notes=self.notes,
            discount=self.discount,
            starts_at=self.starts_at,
            job_id=self.job_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_adjustment(code: str, name: str) -> CertificationAdjustment:
    """Starts a certification adjustment in status open."""
    return CertificationAdjustment(
        code=code,
        name=name,
        weight=0.0,
        version=0,
        notes="",
        discount=0.0,
        starts_at=0,
        job_id="",
        contact_email="",
        status=CertificationAdjustmentStatus.OPEN,
    )


class CertificationAdjustmentRule(Protocol):
    """A rule a certification adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CertificationAdjustment) -> list[str]: ...


@dataclass
class CertificationAdjustmentRequiredNameRule:
    message: str

    def check(self, item: CertificationAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: CertificationAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationAdjustmentRequiredNotesRule:
    message: str

    def check(self, item: CertificationAdjustment) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationAdjustmentValidator:
    """Runs every rule of a certification adjustment."""

    rules: list[CertificationAdjustmentRule]

    def validate(self, item: CertificationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_adjustment_validator() -> CertificationAdjustmentValidator:
    return CertificationAdjustmentValidator(
        rules=[CertificationAdjustmentRequiredNameRule(message="certification adjustment needs an entry"), CertificationAdjustmentCodeLengthRule(max_length=1000), CertificationAdjustmentRequiredNotesRule(message="certification adjustment needs an entry")],
    )


class CertificationAdjustmentStore(Protocol):
    """Keeps certification adjustments by code."""

    def find(self, code: str) -> CertificationAdjustment | None: ...

    def save(self, item: CertificationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationAdjustment]: ...


@dataclass
class MemoryCertificationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationAdjustment]
    order: list[str]

    def find(self, code: str) -> CertificationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationAdjustment) -> None:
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

    def list(self) -> list[CertificationAdjustment]:
        out: list[CertificationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_adjustment_store() -> CertificationAdjustmentStore:
    return MemoryCertificationAdjustmentStore(items={}, order=[])


@dataclass
class CachedCertificationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationAdjustmentStore
    entries: dict[str, CertificationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationAdjustment]:
        return self.inner.list()


def new_cached_certification_adjustment_store(
    inner: MemoryCertificationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> CertificationAdjustmentStore:
    return CachedCertificationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationAdjustmentQuery:
    """Selects certification adjustments. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationAdjustment]) -> list[CertificationAdjustment]:
        matched: list[CertificationAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_adjustments(
    store: CertificationAdjustmentStore,
    query: CertificationAdjustmentQuery,
) -> list[CertificationAdjustment]:
    return query.apply(store.list())


class CertificationAdjustmentStep(Protocol):
    """One step of the certification adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationAdjustment, value: float) -> float: ...


@dataclass
class FlaggedCertificationAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCertificationAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCertificationAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationAdjustmentEngine:
    """Runs the certification adjustment steps in order and keeps a trace of each."""

    steps: list[CertificationAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationAdjustment) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CertificationAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_adjustment_engine(flags: Registry) -> CertificationAdjustmentEngine:
    return CertificationAdjustmentEngine(
        steps=[FlaggedCertificationAdjustmentAdjuster(flags=flags, flag="certification-adjustment-strict", percent=-1.7), TieredCertificationAdjustmentAdjuster(bounds=[975.0, 2366.0, 3034.0], rates=[1.15, 1.0, 1.05]), CapCertificationAdjustmentAdjuster(cap=26597.0)],
        trace=[],
        floor=3.0,
        ceiling=60604.6,
    )


@dataclass
class CertificationAdjustmentDesk:
    """Moves certification adjustments through their life cycle and keeps a journal of what it did."""

    store: CertificationAdjustmentStore
    validator: CertificationAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: CertificationAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationAdjustmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationAdjustmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification adjustment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_certification_adjustment_desk(
    store: CertificationAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> CertificationAdjustmentDesk:
    return CertificationAdjustmentDesk(
        store=store,
        validator=default_certification_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_adjustment_engine(flags),
    )


def classify_certification_adjustment(score: float) -> str:
    """Names the band a certification adjustment score falls in."""
    if score < 47.6:
        return "high"
    if score < 76.3:
        return "medium"
    if score < 91.1:
        return "minimal"
    if score < 96.8:
        return "critical"
    return "elevated"


def certification_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def certification_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_certification_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
