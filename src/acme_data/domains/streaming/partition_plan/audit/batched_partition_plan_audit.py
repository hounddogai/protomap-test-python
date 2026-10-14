"""Batched partition plan audits: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedPartitionPlanAuditStatus(StrEnum):
    """Where a batched partition plan audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedPartitionPlanAudit:
    """One batched partition plan audit, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    unit: str
    window_days: int
    reviewer: str
    accuracy: float
    duration_minutes: int
    job_id: str
    ceiling: float
    attempts: int
    status: BatchedPartitionPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPartitionPlanAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPartitionPlanAuditStatus) -> bool:
        match self.status:
            case BatchedPartitionPlanAuditStatus.REQUESTED:
                return next_ == BatchedPartitionPlanAuditStatus.REVOKED or next_ == BatchedPartitionPlanAuditStatus.EXPIRED
            case BatchedPartitionPlanAuditStatus.GRANTED:
                match next_:
                    case BatchedPartitionPlanAuditStatus.REVOKED | BatchedPartitionPlanAuditStatus.EXPIRED:
                        return True
                return False
            case BatchedPartitionPlanAuditStatus.REVOKED:
                match next_:
                    case BatchedPartitionPlanAuditStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedPartitionPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched partition plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(self.ceiling * self.accuracy, 2)

    def copy(self) -> BatchedPartitionPlanAudit:
        return BatchedPartitionPlanAudit(
            code=self.code,
            label=self.label,
            phone=self.phone,
            unit=self.unit,
            window_days=self.window_days,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            ceiling=self.ceiling,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_partition_plan_audit(code: str, label: str) -> BatchedPartitionPlanAudit:
    """Starts a batched partition plan audit in status requested."""
    return BatchedPartitionPlanAudit(
        code=code,
        label=label,
        phone="",
        unit="",
        window_days=0,
        reviewer="",
        accuracy=0.0,
        duration_minutes=0,
        job_id="",
        ceiling=0.0,
        attempts=0,
        status=BatchedPartitionPlanAuditStatus.REQUESTED,
    )


class BatchedPartitionPlanAuditRule(Protocol):
    """A rule a batched partition plan audit must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPartitionPlanAudit) -> list[str]: ...


@dataclass
class BatchedPartitionPlanAuditRequiredUnitRule:
    message: str

    def check(self, item: BatchedPartitionPlanAudit) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanAuditPhoneLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanAudit) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanAuditCodePrefixRule:
    prefix: str

    def check(self, item: BatchedPartitionPlanAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedPartitionPlanAuditValidator:
    """Runs every rule of a batched partition plan audit."""

    rules: list[BatchedPartitionPlanAuditRule]

    def validate(self, item: BatchedPartitionPlanAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPartitionPlanAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPartitionPlanAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_partition_plan_audit_validator() -> BatchedPartitionPlanAuditValidator:
    return BatchedPartitionPlanAuditValidator(
        rules=[BatchedPartitionPlanAuditRequiredUnitRule(message="batched partition plan audit needs a value"), BatchedPartitionPlanAuditPhoneLengthRule(max_length=32), BatchedPartitionPlanAuditCodePrefixRule(prefix="Q")],
    )


class BatchedPartitionPlanAuditStore(Protocol):
    """Keeps batched partition plan audits by code."""

    def find(self, code: str) -> BatchedPartitionPlanAudit | None: ...

    def save(self, item: BatchedPartitionPlanAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPartitionPlanAudit]: ...


@dataclass
class MemoryBatchedPartitionPlanAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPartitionPlanAudit]
    order: list[str]

    def find(self, code: str) -> BatchedPartitionPlanAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPartitionPlanAudit) -> None:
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

    def list(self) -> list[BatchedPartitionPlanAudit]:
        out: list[BatchedPartitionPlanAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_partition_plan_audit_store() -> BatchedPartitionPlanAuditStore:
    return MemoryBatchedPartitionPlanAuditStore(items={}, order=[])


@dataclass
class CachedBatchedPartitionPlanAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPartitionPlanAuditStore
    entries: dict[str, BatchedPartitionPlanAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPartitionPlanAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPartitionPlanAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPartitionPlanAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPartitionPlanAudit]:
        return self.inner.list()


def new_cached_batched_partition_plan_audit_store(
    inner: MemoryBatchedPartitionPlanAuditStore,
    ttl: int,
    clock: Clock,
) -> BatchedPartitionPlanAuditStore:
    return CachedBatchedPartitionPlanAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPartitionPlanAuditQuery:
    """Selects batched partition plan audits. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPartitionPlanAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPartitionPlanAudit]) -> list[BatchedPartitionPlanAudit]:
        matched: list[BatchedPartitionPlanAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_partition_plan_audits(
    store: BatchedPartitionPlanAuditStore,
    query: BatchedPartitionPlanAuditQuery,
) -> list[BatchedPartitionPlanAudit]:
    return query.apply(store.list())


class BatchedPartitionPlanAuditModifier(Protocol):
    """One step of the batched partition plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float: ...


@dataclass
class CapBatchedPartitionPlanAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedPartitionPlanAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedPartitionPlanAuditWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedBatchedPartitionPlanAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedPartitionPlanAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedPartitionPlanAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedPartitionPlanAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedPartitionPlanAuditEngine:
    """Runs the batched partition plan audit steps in order and keeps a trace of each."""

    steps: list[BatchedPartitionPlanAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedPartitionPlanAudit) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[BatchedPartitionPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_partition_plan_audit_engine(flags: Registry) -> BatchedPartitionPlanAuditEngine:
    return BatchedPartitionPlanAuditEngine(
        steps=[CapBatchedPartitionPlanAuditAdjuster(cap=38193.0), PercentBatchedPartitionPlanAuditAdjuster(percent=-2.8), BatchedPartitionPlanAuditWindowDaysOffsetAdjuster(weight=1.35), FlaggedBatchedPartitionPlanAuditAdjuster(flags=flags, flag="batched-partition-plan-audit-tiered", percent=-9.7), MinimumBatchedPartitionPlanAuditAdjuster(minimum=47.6), RoundingBatchedPartitionPlanAuditAdjuster(step=5.0)],
        trace=[],
        floor=0.5,
        ceiling=17415.2,
    )


@dataclass
class BatchedPartitionPlanAuditView:
    """How screens and exports show a batched partition plan audit."""

    code_text: str
    label: str
    phone_text: str
    unit: str
    window_days: str
    reviewer: str
    accuracy_text: str
    duration_minutes_text: str
    job_id: str
    ceiling_text: str
    attempts: str
    status_label: str


def to_batched_partition_plan_audit_view(item: BatchedPartitionPlanAudit) -> BatchedPartitionPlanAuditView:
    return BatchedPartitionPlanAuditView(
        code_text=item.code,
        label=item.label,
        phone_text=truncate(item.phone, 120),
        unit=item.unit,
        window_days=str(item.window_days),
        reviewer=item.reviewer,
        accuracy_text=format(item.accuracy, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        job_id=item.job_id,
        ceiling_text=format(item.ceiling, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_batched_partition_plan_audit_views(
    items: list[BatchedPartitionPlanAudit],
) -> list[BatchedPartitionPlanAuditView]:
    views: list[BatchedPartitionPlanAuditView] = []
    for item in items:
        views.append(to_batched_partition_plan_audit_view(item))
    return views


def sum_batched_partition_plan_audit_view(view: BatchedPartitionPlanAuditView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_accuracy = float(view.accuracy_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_window_days) + parsed_accuracy + float(parsed_duration_minutes)


@dataclass
class BatchedPartitionPlanAuditCoordinator:
    """Moves batched partition plan audits through their life cycle and keeps a journal of what it did."""

    store: BatchedPartitionPlanAuditStore
    validator: BatchedPartitionPlanAuditValidator
    clock: Clock
    journal: list[str]
    engine: BatchedPartitionPlanAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPartitionPlanAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPartitionPlanAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched partition plan audit {code} not found")
        result = self.engine.compute(item)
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


def new_batched_partition_plan_audit_coordinator(
    store: BatchedPartitionPlanAuditStore,
    clock: Clock,
    flags: Registry,
) -> BatchedPartitionPlanAuditCoordinator:
    return BatchedPartitionPlanAuditCoordinator(
        store=store,
        validator=default_batched_partition_plan_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_partition_plan_audit_engine(flags),
    )


def batched_partition_plan_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_batched_partition_plan_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_partition_plan_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-partition-plan-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_partition_plan_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
