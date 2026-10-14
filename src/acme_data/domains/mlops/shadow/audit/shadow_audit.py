"""Shadow audits: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.cycle.pending_evaluation_cycle import (
    PendingEvaluationCycle,
    pending_evaluation_cycle_bucket,
)
from acme_data.kit.text import normalize


class ShadowAuditStatus(StrEnum):
    """Where a shadow audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowAudit:
    """One shadow audit, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    drift: float
    attributes: dict[str, str]
    amount: float
    row_count: int
    window_days: int
    approved: bool
    accuracy: float
    limit: int
    status: ShadowAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowAuditStatus) -> bool:
        match self.status:
            case ShadowAuditStatus.REQUESTED:
                return next_ == ShadowAuditStatus.GRANTED or next_ == ShadowAuditStatus.EXPIRED
            case ShadowAuditStatus.GRANTED:
                match next_:
                    case ShadowAuditStatus.REVOKED | ShadowAuditStatus.EXPIRED:
                        return True
                return False
            case ShadowAuditStatus.REVOKED:
                return next_ == ShadowAuditStatus.EXPIRED
        return False

    def move_to(self, next_: ShadowAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.limit) + float(self.window_days), 2)

    def copy(self) -> ShadowAudit:
        return ShadowAudit(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            drift=self.drift,
            attributes=self.attributes,
            amount=self.amount,
            row_count=self.row_count,
            window_days=self.window_days,
            approved=self.approved,
            accuracy=self.accuracy,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_audit(code: str, label: str) -> ShadowAudit:
    """Starts a shadow audit in status requested."""
    return ShadowAudit(
        code=code,
        label=label,
        created_at=0,
        drift=0.0,
        attributes={},
        amount=0.0,
        row_count=0,
        window_days=0,
        approved=False,
        accuracy=0.0,
        limit=0,
        status=ShadowAuditStatus.REQUESTED,
    )


class ShadowAuditRule(Protocol):
    """A rule a shadow audit must pass. Check returns its problems, or none."""

    def check(self, item: ShadowAudit) -> list[str]: ...


@dataclass
class ShadowAuditAmountRangeRule:
    min: float
    max: float

    def check(self, item: ShadowAudit) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ShadowAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: ShadowAudit) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowAuditRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ShadowAudit) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ShadowAuditRequiredCodeRule:
    message: str

    def check(self, item: ShadowAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowAuditAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ShadowAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class ShadowAuditCodePrefixRule:
    prefix: str

    def check(self, item: ShadowAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowAuditValidator:
    """Runs every rule of a shadow audit."""

    rules: list[ShadowAuditRule]

    def validate(self, item: ShadowAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_audit_validator() -> ShadowAuditValidator:
    return ShadowAuditValidator(
        rules=[ShadowAuditAmountRangeRule(min=8.0, max=900.7), ShadowAuditDriftRangeRule(min=0.0, max=3311.5), ShadowAuditRowCountRangeRule(min=255, max=3600), ShadowAuditRequiredCodeRule(message="shadow audit needs an entry"), ShadowAuditAllowedLabelRule(allowed=["adaptive"]), ShadowAuditCodePrefixRule(prefix="Q")],
    )


@dataclass
class ShadowAuditView:
    """How screens and exports show a shadow audit."""

    code_text: str
    label: str
    created_at: str
    drift: str
    amount: str
    row_count: str
    window_days_text: str
    approved: str
    accuracy: str
    limit_text: str
    status_label: str


def to_shadow_audit_view(item: ShadowAudit) -> ShadowAuditView:
    return ShadowAuditView(
        code_text=item.code,
        label=item.label,
        created_at=str(item.created_at),
        drift=format(item.drift, ".2f"),
        amount=format(item.amount, ".2f"),
        row_count=str(item.row_count),
        window_days_text=str(item.window_days),
        approved=f"{item.approved}",
        accuracy=format(item.accuracy, ".2f"),
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_audit_views(items: list[ShadowAudit]) -> list[ShadowAuditView]:
    views: list[ShadowAuditView] = []
    for item in items:
        views.append(to_shadow_audit_view(item))
    return views


def sum_shadow_audit_view(view: ShadowAuditView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_drift = float(view.drift)
    parsed_amount = float(view.amount)
    return float(parsed_created_at) + parsed_drift + parsed_amount


def classify_shadow_audit(score: float) -> str:
    """Names the band a shadow audit score falls in."""
    if score < 15.4:
        return "ok"
    if score < 28.2:
        return "minimal"
    return "low"


def shadow_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_pending_evaluation_cycles_for_audit(items: list[PendingEvaluationCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_shadow_audits_from_cycle(items: list[PendingEvaluationCycle]) -> list[ShadowAudit]:
    out: list[ShadowAudit] = []
    for item in items:
        derived = new_shadow_audit(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_shadow_audit(item: ShadowAudit) -> str:
    return pending_evaluation_cycle_bucket(item.effective_total())
