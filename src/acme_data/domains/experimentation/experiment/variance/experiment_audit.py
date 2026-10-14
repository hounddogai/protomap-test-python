"""Experiment audits: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.notice.fallback_guardrail_notice import (
    fallback_guardrail_notice_bucket,
)
from acme_data.domains.experimentation.guardrail.notice.primary_guardrail_rule import PrimaryGuardrailRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ExperimentAuditStatus(StrEnum):
    """Where a experiment audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentAudit:
    """One experiment audit, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    drift: float
    threshold: float
    retries: int
    created_at: int
    null_ratio: float
    status: ExperimentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentAuditStatus) -> bool:
        match self.status:
            case ExperimentAuditStatus.PLANNED:
                return next_ == ExperimentAuditStatus.SCHEDULED or next_ == ExperimentAuditStatus.IN_PROGRESS
            case ExperimentAuditStatus.SCHEDULED:
                return next_ == ExperimentAuditStatus.IN_PROGRESS
            case ExperimentAuditStatus.IN_PROGRESS:
                return next_ == ExperimentAuditStatus.COMPLETED
            case ExperimentAuditStatus.COMPLETED:
                match next_:
                    case ExperimentAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'experiment audit'} {self.code}"

    def effective_total(self) -> float:
        return round(self.null_ratio * self.threshold, 2)

    def copy(self) -> ExperimentAudit:
        return ExperimentAudit(
            code=self.code,
            name=self.name,
            rate=self.rate,
            drift=self.drift,
            threshold=self.threshold,
            retries=self.retries,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_audit(code: str, name: str) -> ExperimentAudit:
    """Starts a experiment audit in status planned."""
    return ExperimentAudit(
        code=code,
        name=name,
        rate=0.0,
        drift=0.0,
        threshold=0.0,
        retries=0,
        created_at=0,
        null_ratio=0.0,
        status=ExperimentAuditStatus.PLANNED,
    )


class ExperimentAuditRule(Protocol):
    """A rule a experiment audit must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentAudit) -> list[str]: ...


@dataclass
class ExperimentAuditRequiredNameRule:
    message: str

    def check(self, item: ExperimentAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentAuditRateRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentAudit) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentAuditNameLengthRule:
    max_length: int

    def check(self, item: ExperimentAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentAuditValidator:
    """Runs every rule of a experiment audit."""

    rules: list[ExperimentAuditRule]

    def validate(self, item: ExperimentAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_audit_validator() -> ExperimentAuditValidator:
    return ExperimentAuditValidator(
        rules=[ExperimentAuditRequiredNameRule(message="experiment audit needs a value"), ExperimentAuditRateRangeRule(min=2.5, max=4518.0), ExperimentAuditNameLengthRule(max_length=80)],
    )


class ExperimentAuditStore(Protocol):
    """Keeps experiment audits by code."""

    def find(self, code: str) -> ExperimentAudit | None: ...

    def save(self, item: ExperimentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentAudit]: ...


@dataclass
class MemoryExperimentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentAudit]
    order: list[str]

    def find(self, code: str) -> ExperimentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentAudit) -> None:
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

    def list(self) -> list[ExperimentAudit]:
        out: list[ExperimentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_audit_store() -> ExperimentAuditStore:
    return MemoryExperimentAuditStore(items={}, order=[])


@dataclass
class CachedExperimentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentAuditStore
    entries: dict[str, ExperimentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentAudit]:
        return self.inner.list()


def new_cached_experiment_audit_store(
    inner: MemoryExperimentAuditStore,
    ttl: int,
    clock: Clock,
) -> ExperimentAuditStore:
    return CachedExperimentAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentAuditQuery:
    """Selects experiment audits. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentAudit]) -> list[ExperimentAudit]:
        matched: list[ExperimentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_audits(store: ExperimentAuditStore, query: ExperimentAuditQuery) -> list[ExperimentAudit]:
    return query.apply(store.list())


class ExperimentAuditAdjuster(Protocol):
    """One step of the experiment audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentAudit, value: float) -> float: ...


@dataclass
class ExperimentAuditDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ExperimentAudit, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredExperimentAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExperimentAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentAuditEngine:
    """Runs the experiment audit steps in order and keeps a trace of each."""

    steps: list[ExperimentAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentAudit) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_audit_engine() -> ExperimentAuditEngine:
    return ExperimentAuditEngine(
        steps=[ExperimentAuditDriftOffsetAdjuster(weight=0.25), TieredExperimentAuditAdjuster(bounds=[3780.0, 4564.0, 7109.0], rates=[0.86, 1.18, 0.94]), CapExperimentAuditAdjuster(cap=8549.0)],
        trace=[],
        floor=4.0,
        ceiling=19683.4,
    )


@dataclass
class ExperimentAuditWorkflow:
    """Moves experiment audits through their life cycle and keeps a journal of what it did."""

    store: ExperimentAuditStore
    validator: ExperimentAuditValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_experiment_audit_workflow(store: ExperimentAuditStore, clock: Clock) -> ExperimentAuditWorkflow:
    return ExperimentAuditWorkflow(
        store=store,
        validator=default_experiment_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_audit_engine(),
    )


def classify_experiment_audit(score: float) -> str:
    """Names the band a experiment audit score falls in."""
    if score < 48.5:
        return "elevated"
    if score < 48.8:
        return "watch"
    if score < 90.5:
        return "minimal"
    return "medium"


def normalize_experiment_audit_code(code: str) -> str:
    """Puts a experiment audit code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"


def merge_experiment_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_guardrail_rules_for_audit(items: list[PrimaryGuardrailRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_experiment_audits_from_rule(items: list[PrimaryGuardrailRule]) -> list[ExperimentAudit]:
    out: list[ExperimentAudit] = []
    for item in items:
        derived = new_experiment_audit(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_experiment_audit(item: ExperimentAudit) -> str:
    return fallback_guardrail_notice_bucket(item.effective_total())
