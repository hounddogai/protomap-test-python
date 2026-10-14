"""Deployment audits: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.batch.default_training_run_batch import DefaultTrainingRunBatch
from acme_data.domains.mlops.training_run.batch.training_run_manifest import training_run_manifest_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DeploymentAuditStatus(StrEnum):
    """Where a deployment audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentAudit:
    """One deployment audit, with what the planners need to act on it."""

    code: str
    name: str
    reviewer: str
    sequence: int
    version: int
    status: DeploymentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentAuditStatus) -> bool:
        match self.status:
            case DeploymentAuditStatus.PLANNED:
                return next_ == DeploymentAuditStatus.COMPLETED
            case DeploymentAuditStatus.SCHEDULED:
                match next_:
                    case DeploymentAuditStatus.COMPLETED:
                        return True
                return False
            case DeploymentAuditStatus.IN_PROGRESS:
                return next_ == DeploymentAuditStatus.CANCELLED
            case DeploymentAuditStatus.COMPLETED:
                return next_ == DeploymentAuditStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(float(self.sequence) + float(self.version), 2)

    def copy(self) -> DeploymentAudit:
        return DeploymentAudit(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sequence=self.sequence,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_audit(code: str, name: str) -> DeploymentAudit:
    """Starts a deployment audit in status planned."""
    return DeploymentAudit(
        code=code,
        name=name,
        reviewer="",
        sequence=0,
        version=0,
        status=DeploymentAuditStatus.PLANNED,
    )


class DeploymentAuditRule(Protocol):
    """A rule a deployment audit must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentAudit) -> list[str]: ...


@dataclass
class DeploymentAuditVersionRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentAudit) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentAuditReviewerLengthRule:
    max_length: int

    def check(self, item: DeploymentAudit) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentAuditAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: DeploymentAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is above maximum"]
        return []


@dataclass
class DeploymentAuditSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentAudit) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DeploymentAuditValidator:
    """Runs every rule of a deployment audit."""

    rules: list[DeploymentAuditRule]

    def validate(self, item: DeploymentAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_audit_validator() -> DeploymentAuditValidator:
    return DeploymentAuditValidator(
        rules=[DeploymentAuditVersionRangeRule(min=80, max=1000), DeploymentAuditReviewerLengthRule(max_length=255), DeploymentAuditAllowedReviewerRule(allowed=[]), DeploymentAuditSequenceRangeRule(min=64, max=80)],
    )


class DeploymentAuditStore(Protocol):
    """Keeps deployment audits by code."""

    def find(self, code: str) -> DeploymentAudit | None: ...

    def save(self, item: DeploymentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentAudit]: ...


@dataclass
class MemoryDeploymentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentAudit]
    order: list[str]

    def find(self, code: str) -> DeploymentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentAudit) -> None:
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

    def list(self) -> list[DeploymentAudit]:
        out: list[DeploymentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_audit_store() -> DeploymentAuditStore:
    return MemoryDeploymentAuditStore(items={}, order=[])


@dataclass
class CachedDeploymentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentAuditStore
    entries: dict[str, DeploymentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentAudit]:
        return self.inner.list()


def new_cached_deployment_audit_store(
    inner: MemoryDeploymentAuditStore,
    ttl: int,
    clock: Clock,
) -> DeploymentAuditStore:
    return CachedDeploymentAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentAuditQuery:
    """Selects deployment audits. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentAudit]) -> list[DeploymentAudit]:
        matched: list[DeploymentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_audits(store: DeploymentAuditStore, query: DeploymentAuditQuery) -> list[DeploymentAudit]:
    return query.apply(store.list())


class DeploymentAuditAdjuster(Protocol):
    """One step of the deployment audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentAudit, value: float) -> float: ...


@dataclass
class RoundingDeploymentAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameDeploymentAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDeploymentAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeploymentAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDeploymentAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentAuditEngine:
    """Runs the deployment audit steps in order and keeps a trace of each."""

    steps: list[DeploymentAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentAudit) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_audit_engine(flags: Registry) -> DeploymentAuditEngine:
    return DeploymentAuditEngine(
        steps=[RoundingDeploymentAuditAdjuster(step=0.25), NameDeploymentAuditAdjuster(factors={"central": 1.19, "north": 0.77, "south": 0.82}), FlaggedDeploymentAuditAdjuster(flags=flags, flag="deployment-audit-fallback", percent=1.7), CapDeploymentAuditAdjuster(cap=5451.0), PercentDeploymentAuditAdjuster(percent=-4.5)],
        trace=[],
        floor=0.5,
        ceiling=82170.8,
    )


@dataclass
class DeploymentAuditWorkflow:
    """Moves deployment audits through their life cycle and keeps a journal of what it did."""

    store: DeploymentAuditStore
    validator: DeploymentAuditValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_deployment_audit_workflow(
    store: DeploymentAuditStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentAuditWorkflow:
    return DeploymentAuditWorkflow(
        store=store,
        validator=default_deployment_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_audit_engine(flags),
    )


def normalize_deployment_audit_code(code: str) -> str:
    """Puts a deployment audit code in its canonical DA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DA-"):
        return clean
    return f"DA-{clean.replace(' ', '-')}"


def deployment_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_deployment_audit(score: float) -> str:
    """Names the band a deployment audit score falls in."""
    if score < 56.7:
        return "low"
    if score < 87.1:
        return "medium"
    return "critical"


def merge_deployment_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_training_run_batches_for_audit(items: list[DefaultTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_deployment_audits_from_batch(items: list[DefaultTrainingRunBatch]) -> list[DeploymentAudit]:
    out: list[DeploymentAudit] = []
    for item in items:
        derived = new_deployment_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_deployment_audit(item: DeploymentAudit) -> float:
    return training_run_manifest_weight(3, True)
