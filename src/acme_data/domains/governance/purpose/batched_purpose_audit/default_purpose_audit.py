"""Default purpose audits: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultPurposeAuditStatus(StrEnum):
    """Where a default purpose audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultPurposeAudit:
    """One default purpose audit, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    amount: float
    bytes_scanned: int
    ends_at: int
    window_days: int
    status: DefaultPurposeAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPurposeAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultPurposeAuditStatus) -> bool:
        match self.status:
            case DefaultPurposeAuditStatus.DRAFT:
                return next_ == DefaultPurposeAuditStatus.SUSPENDED
            case DefaultPurposeAuditStatus.PENDING:
                return next_ == DefaultPurposeAuditStatus.SUSPENDED or next_ == DefaultPurposeAuditStatus.CLOSED
            case DefaultPurposeAuditStatus.ACTIVE:
                return next_ == DefaultPurposeAuditStatus.SUSPENDED or next_ == DefaultPurposeAuditStatus.CLOSED
            case DefaultPurposeAuditStatus.SUSPENDED:
                return next_ == DefaultPurposeAuditStatus.CLOSED
        return False

    def move_to(self, next_: DefaultPurposeAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default purpose audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default purpose audit'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.window_days) * float(self.bytes_scanned), 2)

    def copy(self) -> DefaultPurposeAudit:
        return DefaultPurposeAudit(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            ends_at=self.ends_at,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_purpose_audit(code: str, name: str) -> DefaultPurposeAudit:
    """Starts a default purpose audit in status draft."""
    return DefaultPurposeAudit(
        code=code,
        name=name,
        sequence=0,
        amount=0.0,
        bytes_scanned=0,
        ends_at=0,
        window_days=0,
        status=DefaultPurposeAuditStatus.DRAFT,
    )


class DefaultPurposeAuditRule(Protocol):
    """A rule a default purpose audit must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPurposeAudit) -> list[str]: ...


@dataclass
class DefaultPurposeAuditAmountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultPurposeAudit) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposeAuditCodePrefixRule:
    prefix: str

    def check(self, item: DefaultPurposeAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultPurposeAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultPurposeAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class DefaultPurposeAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultPurposeAudit) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposeAuditCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPurposeAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposeAuditValidator:
    """Runs every rule of a default purpose audit."""

    rules: list[DefaultPurposeAuditRule]

    def validate(self, item: DefaultPurposeAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultPurposeAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPurposeAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_purpose_audit_validator() -> DefaultPurposeAuditValidator:
    return DefaultPurposeAuditValidator(
        rules=[DefaultPurposeAuditAmountRangeRule(min=2.6, max=1117.8), DefaultPurposeAuditCodePrefixRule(prefix="ACM"), DefaultPurposeAuditAllowedNameRule(allowed=["scheduled", "fallback"]), DefaultPurposeAuditBytesScannedRangeRule(min=255, max=3600), DefaultPurposeAuditCodeLengthRule(max_length=64)],
    )


class DefaultPurposeAuditStep(Protocol):
    """One step of the default purpose audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPurposeAudit, value: float) -> float: ...


@dataclass
class MinimumDefaultPurposeAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultPurposeAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultPurposeAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultPurposeAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDefaultPurposeAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultPurposeAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultPurposeAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultPurposeAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultPurposeAuditEngine:
    """Runs the default purpose audit steps in order and keeps a trace of each."""

    steps: list[DefaultPurposeAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultPurposeAudit) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[DefaultPurposeAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_purpose_audit_engine() -> DefaultPurposeAuditEngine:
    return DefaultPurposeAuditEngine(
        steps=[MinimumDefaultPurposeAuditAdjuster(minimum=20.8), PercentDefaultPurposeAuditAdjuster(percent=1.9), NameDefaultPurposeAuditAdjuster(factors={"online": 1.06, "west": 1.19}), CapDefaultPurposeAuditAdjuster(cap=624.0)],
        trace=[],
        floor=1.8,
        ceiling=42026.8,
    )


@dataclass
class DefaultPurposeAuditView:
    """How screens and exports show a default purpose audit."""

    code: str
    name: str
    sequence_text: str
    amount: str
    bytes_scanned_text: str
    ends_at: str
    window_days: str
    status_label: str


def to_default_purpose_audit_view(item: DefaultPurposeAudit) -> DefaultPurposeAuditView:
    return DefaultPurposeAuditView(
        code=truncate(item.code, 80),
        name=item.name,
        sequence_text=str(item.sequence),
        amount=format(item.amount, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        ends_at=str(item.ends_at),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_default_purpose_audit_views(items: list[DefaultPurposeAudit]) -> list[DefaultPurposeAuditView]:
    views: list[DefaultPurposeAuditView] = []
    for item in items:
        views.append(to_default_purpose_audit_view(item))
    return views


def sum_default_purpose_audit_view(view: DefaultPurposeAuditView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_amount = float(view.amount)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_sequence) + parsed_amount + float(parsed_bytes_scanned)


def default_purpose_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59553.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59553.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_purpose_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-purpose-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
