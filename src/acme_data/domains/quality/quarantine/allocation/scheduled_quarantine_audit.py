"""Scheduled quarantine audits: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.batch.adaptive_check_run_review import adaptive_check_run_review_bucket
from acme_data.domains.quality.check_run.batch.check_run_rule import CheckRunRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledQuarantineAuditStatus(StrEnum):
    """Where a scheduled quarantine audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledQuarantineAudit:
    """The record of a scheduled quarantine audit and its current status."""

    code: str
    title: str
    limit: int
    partition: str
    floor_value: float
    notes: str
    contact_email: str
    external_ref: str
    budget: float
    status: ScheduledQuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineAuditStatus) -> bool:
        match self.status:
            case ScheduledQuarantineAuditStatus.PROPOSED:
                return next_ == ScheduledQuarantineAuditStatus.APPROVED or next_ == ScheduledQuarantineAuditStatus.REJECTED
            case ScheduledQuarantineAuditStatus.APPROVED:
                match next_:
                    case ScheduledQuarantineAuditStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledQuarantineAuditStatus.REJECTED:
                return next_ == ScheduledQuarantineAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledQuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled quarantine audit'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.limit) - self.floor_value, 2)

    def copy(self) -> ScheduledQuarantineAudit:
        return ScheduledQuarantineAudit(
            code=self.code,
            title=self.title,
            limit=self.limit,
            partition=self.partition,
            floor_value=self.floor_value,
            notes=self.notes,
            contact_email=self.contact_email,
            external_ref=self.external_ref,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_quarantine_audit(code: str, title: str) -> ScheduledQuarantineAudit:
    """Starts a scheduled quarantine audit in status proposed."""
    return ScheduledQuarantineAudit(
        code=code,
        title=title,
        limit=0,
        partition="",
        floor_value=0.0,
        notes="",
        contact_email="",
        external_ref="",
        budget=0.0,
        status=ScheduledQuarantineAuditStatus.PROPOSED,
    )


class ScheduledQuarantineAuditRule(Protocol):
    """A rule a scheduled quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQuarantineAudit) -> list[str]: ...


@dataclass
class ScheduledQuarantineAuditPartitionLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineAudit) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledQuarantineAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class ScheduledQuarantineAuditRequiredNotesRule:
    message: str

    def check(self, item: ScheduledQuarantineAudit) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQuarantineAuditNotesLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineAudit) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineAuditLimitRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledQuarantineAudit) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQuarantineAuditValidator:
    """Runs every rule of a scheduled quarantine audit."""

    rules: list[ScheduledQuarantineAuditRule]

    def validate(self, item: ScheduledQuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_quarantine_audit_validator() -> ScheduledQuarantineAuditValidator:
    return ScheduledQuarantineAuditValidator(
        rules=[ScheduledQuarantineAuditPartitionLengthRule(max_length=255), ScheduledQuarantineAuditAllowedCodeRule(allowed=["adaptive"]), ScheduledQuarantineAuditRequiredNotesRule(message="scheduled quarantine audit needs this field"), ScheduledQuarantineAuditNotesLengthRule(max_length=64), ScheduledQuarantineAuditLimitRangeRule(min=3600, max=86400)],
    )


class ScheduledQuarantineAuditStore(Protocol):
    """Keeps scheduled quarantine audits by code."""

    def find(self, code: str) -> ScheduledQuarantineAudit | None: ...

    def save(self, item: ScheduledQuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQuarantineAudit]: ...


@dataclass
class MemoryScheduledQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQuarantineAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledQuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQuarantineAudit) -> None:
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

    def list(self) -> list[ScheduledQuarantineAudit]:
        out: list[ScheduledQuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_quarantine_audit_store() -> ScheduledQuarantineAuditStore:
    return MemoryScheduledQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedScheduledQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQuarantineAuditStore
    entries: dict[str, ScheduledQuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQuarantineAudit]:
        return self.inner.list()


def new_cached_scheduled_quarantine_audit_store(
    inner: MemoryScheduledQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQuarantineAuditStore:
    return CachedScheduledQuarantineAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQuarantineAuditQuery:
    """Selects scheduled quarantine audits. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQuarantineAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQuarantineAudit]) -> list[ScheduledQuarantineAudit]:
        matched: list[ScheduledQuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_quarantine_audits(
    store: ScheduledQuarantineAuditStore,
    query: ScheduledQuarantineAuditQuery,
) -> list[ScheduledQuarantineAudit]:
    return query.apply(store.list())


class ScheduledQuarantineAuditAdjuster(Protocol):
    """One step of the scheduled quarantine audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQuarantineAudit, value: float) -> float: ...


@dataclass
class CapScheduledQuarantineAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledQuarantineAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledQuarantineAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQuarantineAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledQuarantineAuditFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ScheduledQuarantineAudit, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RoundingScheduledQuarantineAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledQuarantineAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledQuarantineAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledQuarantineAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledQuarantineAuditEngine:
    """Runs the scheduled quarantine audit steps in order and keeps a trace of each."""

    steps: list[ScheduledQuarantineAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledQuarantineAudit) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQuarantineAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_quarantine_audit_engine(flags: Registry) -> ScheduledQuarantineAuditEngine:
    return ScheduledQuarantineAuditEngine(
        steps=[CapScheduledQuarantineAuditAdjuster(cap=31355.0), FlaggedScheduledQuarantineAuditAdjuster(flags=flags, flag="scheduled-quarantine-audit-capped", percent=5.7), ScheduledQuarantineAuditFloorValueOffsetAdjuster(weight=0.28), RoundingScheduledQuarantineAuditAdjuster(step=0.25), MinimumScheduledQuarantineAuditAdjuster(minimum=27.3)],
        trace=[],
        floor=0.3,
        ceiling=90261.5,
    )


@dataclass
class ScheduledQuarantineAuditView:
    """How screens and exports show a scheduled quarantine audit."""

    code: str
    title_text: str
    limit: str
    partition_text: str
    floor_value: str
    notes: str
    contact_email: str
    external_ref_text: str
    budget_text: str
    status_label: str


def to_scheduled_quarantine_audit_view(item: ScheduledQuarantineAudit) -> ScheduledQuarantineAuditView:
    return ScheduledQuarantineAuditView(
        code=item.code,
        title_text=item.title,
        limit=str(item.limit),
        partition_text=truncate(item.partition, 80),
        floor_value=format(item.floor_value, ".2f"),
        notes=item.notes,
        contact_email=item.contact_email,
        external_ref_text=truncate(item.external_ref, 40),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_quarantine_audit_views(
    items: list[ScheduledQuarantineAudit],
) -> list[ScheduledQuarantineAuditView]:
    views: list[ScheduledQuarantineAuditView] = []
    for item in items:
        views.append(to_scheduled_quarantine_audit_view(item))
    return views


def sum_scheduled_quarantine_audit_view(view: ScheduledQuarantineAuditView) -> float:
    parsed_limit = int(view.limit)
    parsed_floor_value = float(view.floor_value)
    parsed_budget = float(view.budget_text)
    return float(parsed_limit) + parsed_floor_value + parsed_budget


@dataclass
class ScheduledQuarantineAuditCoordinator:
    """Moves scheduled quarantine audits through their life cycle and keeps a journal of what it did."""

    store: ScheduledQuarantineAuditStore
    validator: ScheduledQuarantineAuditValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledQuarantineAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledQuarantineAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledQuarantineAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled quarantine audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_scheduled_quarantine_audit_coordinator(
    store: ScheduledQuarantineAuditStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledQuarantineAuditCoordinator:
    return ScheduledQuarantineAuditCoordinator(
        store=store,
        validator=default_scheduled_quarantine_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_quarantine_audit_engine(flags),
    )


def probe_scheduled_quarantine_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-quarantine-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_quarantine_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_scheduled_quarantine_audit(score: float) -> str:
    """Names the band a scheduled quarantine audit score falls in."""
    if score < 14.3:
        return "minimal"
    if score < 53.2:
        return "high"
    if score < 97.8:
        return "ok"
    return "low"


def summarize_check_run_rules_for_audit(items: list[CheckRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_scheduled_quarantine_audits_from_rule(items: list[CheckRunRule]) -> list[ScheduledQuarantineAudit]:
    out: list[ScheduledQuarantineAudit] = []
    for item in items:
        derived = new_scheduled_quarantine_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_scheduled_quarantine_audit_extra(item: ScheduledQuarantineAudit) -> str:
    return adaptive_check_run_review_bucket(item.adjusted_volume())
