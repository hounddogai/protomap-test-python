"""Domain audits: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DomainAuditStatus(StrEnum):
    """Where a domain audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainAudit:
    """A domain audit as the domain team keeps it."""

    code: str
    name: str
    grace_days: int
    starts_at: int
    freshness_hours: int
    feature_name: str
    owner_id: str
    retries: int
    column: str
    version: int
    status: DomainAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainAuditStatus) -> bool:
        match self.status:
            case DomainAuditStatus.IDLE:
                return next_ == DomainAuditStatus.DRAINING
            case DomainAuditStatus.WARMING:
                match next_:
                    case DomainAuditStatus.STOPPED:
                        return True
                return False
            case DomainAuditStatus.READY:
                return next_ == DomainAuditStatus.STOPPED
            case DomainAuditStatus.DRAINING:
                match next_:
                    case DomainAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'domain audit'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) - float(self.retries), 2)

    def copy(self) -> DomainAudit:
        return DomainAudit(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            retries=self.retries,
            column=self.column,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_domain_audit(code: str, name: str) -> DomainAudit:
    """Starts a domain audit in status idle."""
    return DomainAudit(
        code=code,
        name=name,
        grace_days=0,
        starts_at=0,
        freshness_hours=0,
        feature_name="",
        owner_id="",
        retries=0,
        column="",
        version=0,
        status=DomainAuditStatus.IDLE,
    )


class DomainAuditRule(Protocol):
    """A rule a domain audit must pass. Check returns its problems, or none."""

    def check(self, item: DomainAudit) -> list[str]: ...


@dataclass
class DomainAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DomainAudit) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainAuditStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DomainAudit) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class DomainAuditNameLengthRule:
    max_length: int

    def check(self, item: DomainAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainAuditCodePrefixRule:
    prefix: str

    def check(self, item: DomainAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainAuditValidator:
    """Runs every rule of a domain audit."""

    rules: list[DomainAuditRule]

    def validate(self, item: DomainAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_audit_validator() -> DomainAuditValidator:
    return DomainAuditValidator(
        rules=[DomainAuditRetriesRangeRule(min=80, max=86400), DomainAuditStartsAtRangeRule(min=80, max=80), DomainAuditNameLengthRule(max_length=64), DomainAuditCodePrefixRule(prefix="ACM")],
    )


class DomainAuditAdjuster(Protocol):
    """One step of the domain audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainAudit, value: float) -> float: ...


@dataclass
class FlaggedDomainAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDomainAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDomainAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDomainAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DomainAuditEngine:
    """Runs the domain audit steps in order and keeps a trace of each."""

    steps: list[DomainAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainAudit) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[DomainAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_audit_engine(flags: Registry) -> DomainAuditEngine:
    return DomainAuditEngine(
        steps=[FlaggedDomainAuditAdjuster(flags=flags, flag="domain-audit-global", percent=8.6), MinimumDomainAuditAdjuster(minimum=35.4), PercentDomainAuditAdjuster(percent=-19.0), CapDomainAuditAdjuster(cap=30691.0), RoundingDomainAuditAdjuster(step=0.05)],
        trace=[],
        floor=0.1,
        ceiling=78446.8,
    )


def domain_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def domain_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
