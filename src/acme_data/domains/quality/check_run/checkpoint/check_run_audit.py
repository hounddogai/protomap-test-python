"""Check run audits: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CheckRunAuditStatus(StrEnum):
    """Where a check run audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CheckRunAudit:
    """The record of a check run audit and its current status."""

    code: str
    label: str
    rate: float
    timezone: str
    unit: str
    grace_days: int
    partition: str
    expires_at: int
    status: CheckRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CheckRunAuditStatus) -> bool:
        match self.status:
            case CheckRunAuditStatus.PROPOSED:
                match next_:
                    case CheckRunAuditStatus.REJECTED | CheckRunAuditStatus.WITHDRAWN:
                        return True
                return False
            case CheckRunAuditStatus.APPROVED:
                return next_ == CheckRunAuditStatus.WITHDRAWN
            case CheckRunAuditStatus.REJECTED:
                match next_:
                    case CheckRunAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(self.rate + float(self.expires_at), 2)

    def copy(self) -> CheckRunAudit:
        return CheckRunAudit(
            code=self.code,
            label=self.label,
            rate=self.rate,
            timezone=self.timezone,
            unit=self.unit,
            grace_days=self.grace_days,
            partition=self.partition,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_check_run_audit(code: str, label: str) -> CheckRunAudit:
    """Starts a check run audit in status proposed."""
    return CheckRunAudit(
        code=code,
        label=label,
        rate=0.0,
        timezone="",
        unit="",
        grace_days=0,
        partition="",
        expires_at=0,
        status=CheckRunAuditStatus.PROPOSED,
    )


class CheckRunAuditRule(Protocol):
    """A rule a check run audit must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunAudit) -> list[str]: ...


@dataclass
class CheckRunAuditRequiredTimezoneRule:
    message: str

    def check(self, item: CheckRunAudit) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunAuditCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunAuditGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunAudit) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CheckRunAuditRateRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunAudit) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CheckRunAuditExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunAudit) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunAuditValidator:
    """Runs every rule of a check run audit."""

    rules: list[CheckRunAuditRule]

    def validate(self, item: CheckRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_audit_validator() -> CheckRunAuditValidator:
    return CheckRunAuditValidator(
        rules=[CheckRunAuditRequiredTimezoneRule(message="check run audit needs an entry"), CheckRunAuditCodeLengthRule(max_length=86400), CheckRunAuditGraceDaysRangeRule(min=80, max=120), CheckRunAuditRateRangeRule(min=0.9, max=3178.2), CheckRunAuditExpiresAtRangeRule(min=16, max=120)],
    )


class CheckRunAuditStore(Protocol):
    """Keeps check run audits by code."""

    def find(self, code: str) -> CheckRunAudit | None: ...

    def save(self, item: CheckRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunAudit]: ...


@dataclass
class MemoryCheckRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunAudit]
    order: list[str]

    def find(self, code: str) -> CheckRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunAudit) -> None:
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

    def list(self) -> list[CheckRunAudit]:
        out: list[CheckRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_audit_store() -> CheckRunAuditStore:
    return MemoryCheckRunAuditStore(items={}, order=[])


@dataclass
class CachedCheckRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunAuditStore
    entries: dict[str, CheckRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunAudit]:
        return self.inner.list()


def new_cached_check_run_audit_store(inner: MemoryCheckRunAuditStore, ttl: int, clock: Clock) -> CheckRunAuditStore:
    return CachedCheckRunAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunAuditQuery:
    """Selects check run audits. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunAudit]) -> list[CheckRunAudit]:
        matched: list[CheckRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_audits(store: CheckRunAuditStore, query: CheckRunAuditQuery) -> list[CheckRunAudit]:
    return query.apply(store.list())


class CheckRunAuditAdjuster(Protocol):
    """One step of the check run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunAudit, value: float) -> float: ...


@dataclass
class FlaggedCheckRunAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitCheckRunAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CheckRunAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCheckRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CheckRunAuditEngine:
    """Runs the check run audit steps in order and keeps a trace of each."""

    steps: list[CheckRunAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_audit_engine(flags: Registry) -> CheckRunAuditEngine:
    return CheckRunAuditEngine(
        steps=[FlaggedCheckRunAuditAdjuster(flags=flags, flag="check-run-audit-pending", percent=-7.8), UnitCheckRunAuditAdjuster(factors={"east": 1.3, "online": 0.72, "south": 1.36}), RoundingCheckRunAuditAdjuster(step=5.0)],
        trace=[],
        floor=1.0,
        ceiling=35334.4,
    )


@dataclass
class CheckRunAuditView:
    """How screens and exports show a check run audit."""

    code_text: str
    label: str
    rate: str
    timezone_text: str
    unit_text: str
    grace_days: str
    partition_text: str
    expires_at: str
    status_label: str


def to_check_run_audit_view(item: CheckRunAudit) -> CheckRunAuditView:
    return CheckRunAuditView(
        code_text=truncate(item.code, 40),
        label=item.label,
        rate=format(item.rate, ".2f"),
        timezone_text=truncate(item.timezone, 120),
        unit_text=truncate(item.unit, 64),
        grace_days=str(item.grace_days),
        partition_text=truncate(item.partition, 40),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_audit_views(items: list[CheckRunAudit]) -> list[CheckRunAuditView]:
    views: list[CheckRunAuditView] = []
    for item in items:
        views.append(to_check_run_audit_view(item))
    return views


def sum_check_run_audit_view(view: CheckRunAuditView) -> float:
    parsed_rate = float(view.rate)
    parsed_grace_days = int(view.grace_days)
    parsed_expires_at = int(view.expires_at)
    return parsed_rate + float(parsed_grace_days) + float(parsed_expires_at)


def check_run_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_check_run_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_check_run_audit_code(code: str) -> str:
    """Puts a check run audit code in its canonical CRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRA-"):
        return clean
    return f"CRA-{clean.replace(' ', '-')}"
