"""Tiered schedule audits: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredScheduleAuditStatus(StrEnum):
    """Where a tiered schedule audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredScheduleAudit:
    """The record of a tiered schedule audit and its current status."""

    code: str
    label: str
    maximum: float
    budget: float
    limit: int
    starts_at: int
    active: bool
    job_id: str
    status: TieredScheduleAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredScheduleAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredScheduleAuditStatus) -> bool:
        match self.status:
            case TieredScheduleAuditStatus.IDLE:
                return next_ == TieredScheduleAuditStatus.WARMING
            case TieredScheduleAuditStatus.WARMING:
                return next_ == TieredScheduleAuditStatus.DRAINING
            case TieredScheduleAuditStatus.READY:
                match next_:
                    case TieredScheduleAuditStatus.STOPPED:
                        return True
                return False
            case TieredScheduleAuditStatus.DRAINING:
                return next_ == TieredScheduleAuditStatus.STOPPED
        return False

    def move_to(self, next_: TieredScheduleAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schedule audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(self.budget + self.maximum, 2)

    def copy(self) -> TieredScheduleAudit:
        return TieredScheduleAudit(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            budget=self.budget,
            limit=self.limit,
            starts_at=self.starts_at,
            active=self.active,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_schedule_audit(code: str, label: str) -> TieredScheduleAudit:
    """Starts a tiered schedule audit in status idle."""
    return TieredScheduleAudit(
        code=code,
        label=label,
        maximum=0.0,
        budget=0.0,
        limit=0,
        starts_at=0,
        active=False,
        job_id="",
        status=TieredScheduleAuditStatus.IDLE,
    )


class TieredScheduleAuditRule(Protocol):
    """A rule a tiered schedule audit must pass. Check returns its problems, or none."""

    def check(self, item: TieredScheduleAudit) -> list[str]: ...


@dataclass
class TieredScheduleAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredScheduleAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class TieredScheduleAuditMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TieredScheduleAudit) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredScheduleAuditRequiredLabelRule:
    message: str

    def check(self, item: TieredScheduleAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleAuditCodePrefixRule:
    prefix: str

    def check(self, item: TieredScheduleAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredScheduleAuditJobIdLengthRule:
    max_length: int

    def check(self, item: TieredScheduleAudit) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleAuditValidator:
    """Runs every rule of a tiered schedule audit."""

    rules: list[TieredScheduleAuditRule]

    def validate(self, item: TieredScheduleAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredScheduleAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredScheduleAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schedule_audit_validator() -> TieredScheduleAuditValidator:
    return TieredScheduleAuditValidator(
        rules=[TieredScheduleAuditAllowedCodeRule(allowed=["seasonal", "scheduled"]), TieredScheduleAuditMaximumRangeRule(min=6.5, max=857.5), TieredScheduleAuditRequiredLabelRule(message="tiered schedule audit needs this field"), TieredScheduleAuditCodePrefixRule(prefix="REF"), TieredScheduleAuditJobIdLengthRule(max_length=64)],
    )


class TieredScheduleAuditStore(Protocol):
    """Keeps tiered schedule audits by code."""

    def find(self, code: str) -> TieredScheduleAudit | None: ...

    def save(self, item: TieredScheduleAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredScheduleAudit]: ...


@dataclass
class MemoryTieredScheduleAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredScheduleAudit]
    order: list[str]

    def find(self, code: str) -> TieredScheduleAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredScheduleAudit) -> None:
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

    def list(self) -> list[TieredScheduleAudit]:
        out: list[TieredScheduleAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schedule_audit_store() -> TieredScheduleAuditStore:
    return MemoryTieredScheduleAuditStore(items={}, order=[])


@dataclass
class CachedTieredScheduleAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredScheduleAuditStore
    entries: dict[str, TieredScheduleAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredScheduleAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredScheduleAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredScheduleAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredScheduleAudit]:
        return self.inner.list()


def new_cached_tiered_schedule_audit_store(
    inner: MemoryTieredScheduleAuditStore,
    ttl: int,
    clock: Clock,
) -> TieredScheduleAuditStore:
    return CachedTieredScheduleAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredScheduleAuditQuery:
    """Selects tiered schedule audits. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredScheduleAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredScheduleAudit]) -> list[TieredScheduleAudit]:
        matched: list[TieredScheduleAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schedule_audits(
    store: TieredScheduleAuditStore,
    query: TieredScheduleAuditQuery,
) -> list[TieredScheduleAudit]:
    return query.apply(store.list())


class TieredScheduleAuditFactor(Protocol):
    """One step of the tiered schedule audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredScheduleAudit, value: float) -> float: ...


@dataclass
class RoundingTieredScheduleAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredScheduleAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredScheduleAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredScheduleAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredScheduleAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredScheduleAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredScheduleAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredScheduleAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelTieredScheduleAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredScheduleAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduleAuditEngine:
    """Runs the tiered schedule audit steps in order and keeps a trace of each."""

    steps: list[TieredScheduleAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredScheduleAudit) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[TieredScheduleAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_schedule_audit_engine(flags: Registry) -> TieredScheduleAuditEngine:
    return TieredScheduleAuditEngine(
        steps=[RoundingTieredScheduleAuditAdjuster(step=0.1), CapTieredScheduleAuditAdjuster(cap=13538.0), PercentTieredScheduleAuditAdjuster(percent=23.1), FlaggedTieredScheduleAuditAdjuster(flags=flags, flag="tiered-schedule-audit-primary", percent=-7.0), LabelTieredScheduleAuditAdjuster(factors={"west": 1.33, "east": 1.14})],
        trace=[],
        floor=1.7,
        ceiling=26810.6,
    )


def classify_tiered_schedule_audit(score: float) -> str:
    """Names the band a tiered schedule audit score falls in."""
    if score < 28.2:
        return "ok"
    if score < 41.8:
        return "critical"
    return "medium"


def tiered_schedule_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def tiered_schedule_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6479.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6479.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_schedule_audit_code(code: str) -> str:
    """Puts a tiered schedule audit code in its canonical TSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSA-"):
        return clean
    return f"TSA-{clean.replace(' ', '-')}"
