"""Quarantine audits: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.review.incident_batch import IncidentBatch
from acme_data.domains.quality.incident.review.incident_milestone import classify_incident_milestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class QuarantineAuditStatus(StrEnum):
    """Where a quarantine audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineAudit:
    """A quarantine audit as the quarantine team keeps it."""

    code: str
    name: str
    unit: str
    minimum: float
    attributes: dict[str, str]
    feature_name: str
    status: QuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineAuditStatus) -> bool:
        match self.status:
            case QuarantineAuditStatus.OPEN:
                match next_:
                    case QuarantineAuditStatus.REOPENED:
                        return True
                return False
            case QuarantineAuditStatus.IN_REVIEW:
                return next_ == QuarantineAuditStatus.RESOLVED
            case QuarantineAuditStatus.RESOLVED:
                match next_:
                    case QuarantineAuditStatus.REOPENED | QuarantineAuditStatus.ARCHIVED:
                        return True
                return False
            case QuarantineAuditStatus.REOPENED:
                return next_ == QuarantineAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: QuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> QuarantineAudit:
        return QuarantineAudit(
            code=self.code,
            name=self.name,
            unit=self.unit,
            minimum=self.minimum,
            attributes=self.attributes,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_quarantine_audit(code: str, name: str) -> QuarantineAudit:
    """Starts a quarantine audit in status open."""
    return QuarantineAudit(
        code=code,
        name=name,
        unit="",
        minimum=0.0,
        attributes={},
        feature_name="",
        status=QuarantineAuditStatus.OPEN,
    )


class QuarantineAuditRule(Protocol):
    """A rule a quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineAudit) -> list[str]: ...


@dataclass
class QuarantineAuditNameLengthRule:
    max_length: int

    def check(self, item: QuarantineAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAuditCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAuditAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: QuarantineAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is not allowed"]
        return []


@dataclass
class QuarantineAuditCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineAuditValidator:
    """Runs every rule of a quarantine audit."""

    rules: list[QuarantineAuditRule]

    def validate(self, item: QuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_audit_validator() -> QuarantineAuditValidator:
    return QuarantineAuditValidator(
        rules=[QuarantineAuditNameLengthRule(max_length=1000), QuarantineAuditCodeLengthRule(max_length=120), QuarantineAuditAllowedFeatureNameRule(allowed=["regional", "strict", "batched"]), QuarantineAuditCodePrefixRule(prefix="X")],
    )


class QuarantineAuditStore(Protocol):
    """Keeps quarantine audits by code."""

    def find(self, code: str) -> QuarantineAudit | None: ...

    def save(self, item: QuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineAudit]: ...


@dataclass
class MemoryQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineAudit]
    order: list[str]

    def find(self, code: str) -> QuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineAudit) -> None:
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

    def list(self) -> list[QuarantineAudit]:
        out: list[QuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_audit_store() -> QuarantineAuditStore:
    return MemoryQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineAuditStore
    entries: dict[str, QuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineAudit]:
        return self.inner.list()


def new_cached_quarantine_audit_store(
    inner: MemoryQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> QuarantineAuditStore:
    return CachedQuarantineAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineAuditQuery:
    """Selects quarantine audits. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineAudit]) -> list[QuarantineAudit]:
        matched: list[QuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_audits(store: QuarantineAuditStore, query: QuarantineAuditQuery) -> list[QuarantineAudit]:
    return query.apply(store.list())


class QuarantineAuditStep(Protocol):
    """One step of the quarantine audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineAudit, value: float) -> float: ...


@dataclass
class CapQuarantineAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQuarantineAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQuarantineAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQuarantineAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineAuditEngine:
    """Runs the quarantine audit steps in order and keeps a trace of each."""

    steps: list[QuarantineAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_audit_engine(flags: Registry) -> QuarantineAuditEngine:
    return QuarantineAuditEngine(
        steps=[CapQuarantineAuditAdjuster(cap=9930.0), TieredQuarantineAuditAdjuster(bounds=[1586.0, 2201.0], rates=[0.93, 0.89]), FlaggedQuarantineAuditAdjuster(flags=flags, flag="quarantine-audit-adaptive", percent=4.4), MinimumQuarantineAuditAdjuster(minimum=28.8)],
        trace=[],
        floor=2.2,
        ceiling=70056.3,
    )


@dataclass
class QuarantineAuditManager:
    """Moves quarantine audits through their life cycle and keeps a journal of what it did."""

    store: QuarantineAuditStore
    validator: QuarantineAuditValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineAuditStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineAuditStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine audit {code} not found")
        result = self.engine.compute(item)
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


def new_quarantine_audit_manager(
    store: QuarantineAuditStore,
    clock: Clock,
    flags: Registry,
) -> QuarantineAuditManager:
    return QuarantineAuditManager(
        store=store,
        validator=default_quarantine_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_audit_engine(flags),
    )


def quarantine_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_quarantine_audit_code(code: str) -> str:
    """Puts a quarantine audit code in its canonical QA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QA-"):
        return clean
    return f"QA-{clean.replace(' ', '-')}"


def summarize_incident_batches_for_audit(items: list[IncidentBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_quarantine_audits_from_batch(items: list[IncidentBatch]) -> list[QuarantineAudit]:
    out: list[QuarantineAudit] = []
    for item in items:
        derived = new_quarantine_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_quarantine_audit(item: QuarantineAudit) -> str:
    return classify_incident_milestone(item.measured_value())
