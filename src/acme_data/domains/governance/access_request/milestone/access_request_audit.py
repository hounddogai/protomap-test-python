"""Access request audits: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestAuditStatus(StrEnum):
    """Where a access request audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestAudit:
    """A access request audit. Its code is unique within a tenant."""

    code: str
    title: str
    unit: str
    batch_size: int
    updated_at: int
    partition: str
    reviewer: str
    limit: int
    retries: int
    external_ref: str
    dataset_id: str
    status: AccessRequestAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestAuditStatus) -> bool:
        match self.status:
            case AccessRequestAuditStatus.OPEN:
                return next_ == AccessRequestAuditStatus.RESOLVED
            case AccessRequestAuditStatus.IN_REVIEW:
                match next_:
                    case AccessRequestAuditStatus.RESOLVED | AccessRequestAuditStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestAuditStatus.RESOLVED:
                match next_:
                    case AccessRequestAuditStatus.REOPENED | AccessRequestAuditStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestAuditStatus.REOPENED:
                return next_ == AccessRequestAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: AccessRequestAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) + float(self.retries), 2)

    def copy(self) -> AccessRequestAudit:
        return AccessRequestAudit(
            code=self.code,
            title=self.title,
            unit=self.unit,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            partition=self.partition,
            reviewer=self.reviewer,
            limit=self.limit,
            retries=self.retries,
            external_ref=self.external_ref,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_access_request_audit(code: str, title: str) -> AccessRequestAudit:
    """Starts a access request audit in status open."""
    return AccessRequestAudit(
        code=code,
        title=title,
        unit="",
        batch_size=0,
        updated_at=0,
        partition="",
        reviewer="",
        limit=0,
        retries=0,
        external_ref="",
        dataset_id="",
        status=AccessRequestAuditStatus.OPEN,
    )


class AccessRequestAuditRule(Protocol):
    """A rule a access request audit must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestAudit) -> list[str]: ...


@dataclass
class AccessRequestAuditAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: AccessRequestAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is missing"]
        return []


@dataclass
class AccessRequestAuditCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestAuditUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestAudit) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestAuditCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestAuditRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestAuditValidator:
    """Runs every rule of a access request audit."""

    rules: list[AccessRequestAuditRule]

    def validate(self, item: AccessRequestAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_audit_validator() -> AccessRequestAuditValidator:
    return AccessRequestAuditValidator(
        rules=[AccessRequestAuditAllowedExternalRefRule(allowed=[]), AccessRequestAuditCodePrefixRule(prefix="Q"), AccessRequestAuditUpdatedAtRangeRule(min=64, max=3600), AccessRequestAuditCodeLengthRule(max_length=255), AccessRequestAuditRequiredCodeRule(message="access request audit needs an entry")],
    )


class AccessRequestAuditFactor(Protocol):
    """One step of the access request audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestAudit, value: float) -> float: ...


@dataclass
class RoundingAccessRequestAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAccessRequestAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAccessRequestAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestAuditEngine:
    """Runs the access request audit steps in order and keeps a trace of each."""

    steps: list[AccessRequestAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestAudit) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_audit_engine() -> AccessRequestAuditEngine:
    return AccessRequestAuditEngine(
        steps=[RoundingAccessRequestAuditAdjuster(step=0.25), CapAccessRequestAuditAdjuster(cap=38012.0), PercentAccessRequestAuditAdjuster(percent=17.8)],
        trace=[],
        floor=3.2,
        ceiling=53715.6,
    )


@dataclass
class AccessRequestAuditReport:
    """Totals of access request audits by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_access_request_audit_report(
    title: str,
    items: list[AccessRequestAudit],
    clock: Clock,
) -> AccessRequestAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_access_request_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def access_request_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_access_request_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
