"""Masking rule audits: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.draft.consent_cycle import consent_cycle_weight
from acme_data.domains.governance.consent.draft.consent_draft import ConsentDraft
from acme_data.domains.governance.masking_rule.entry.capped_masking_rule_allocation import (
    CappedMaskingRuleAllocation,
)
from acme_data.domains.governance.masking_rule.entry.masking_rule_plan import classify_masking_rule_plan
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MaskingRuleAuditStatus(StrEnum):
    """Where a masking rule audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MaskingRuleAudit:
    """A masking rule audit as the masking rule team keeps it."""

    code: str
    name: str
    bytes_scanned: int
    quantity: int
    watermark: int
    accuracy: float
    description: str
    ends_at: int
    version: int
    status: MaskingRuleAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleAuditStatus) -> bool:
        match self.status:
            case MaskingRuleAuditStatus.PLANNED:
                match next_:
                    case MaskingRuleAuditStatus.SCHEDULED | MaskingRuleAuditStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleAuditStatus.SCHEDULED:
                match next_:
                    case MaskingRuleAuditStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleAuditStatus.IN_PROGRESS:
                match next_:
                    case MaskingRuleAuditStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleAuditStatus.COMPLETED:
                return next_ == MaskingRuleAuditStatus.CANCELLED
        return False

    def move_to(self, next_: MaskingRuleAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'masking rule audit'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.version) - float(self.ends_at), 2)

    def copy(self) -> MaskingRuleAudit:
        return MaskingRuleAudit(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            quantity=self.quantity,
            watermark=self.watermark,
            accuracy=self.accuracy,
            description=self.description,
            ends_at=self.ends_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_audit(code: str, name: str) -> MaskingRuleAudit:
    """Starts a masking rule audit in status planned."""
    return MaskingRuleAudit(
        code=code,
        name=name,
        bytes_scanned=0,
        quantity=0,
        watermark=0,
        accuracy=0.0,
        description="",
        ends_at=0,
        version=0,
        status=MaskingRuleAuditStatus.PLANNED,
    )


class MaskingRuleAuditRule(Protocol):
    """A rule a masking rule audit must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleAudit) -> list[str]: ...


@dataclass
class MaskingRuleAuditCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleAuditCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleAuditNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleAuditValidator:
    """Runs every rule of a masking rule audit."""

    rules: list[MaskingRuleAuditRule]

    def validate(self, item: MaskingRuleAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_audit_validator() -> MaskingRuleAuditValidator:
    return MaskingRuleAuditValidator(
        rules=[MaskingRuleAuditCodePrefixRule(prefix="REF"), MaskingRuleAuditCodeLengthRule(max_length=86400), MaskingRuleAuditNameLengthRule(max_length=3600)],
    )


class MaskingRuleAuditAdjuster(Protocol):
    """One step of the masking rule audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleAudit, value: float) -> float: ...


@dataclass
class TieredMaskingRuleAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMaskingRuleAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameMaskingRuleAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MaskingRuleAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleAuditEngine:
    """Runs the masking rule audit steps in order and keeps a trace of each."""

    steps: list[MaskingRuleAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MaskingRuleAudit) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[MaskingRuleAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_masking_rule_audit_engine() -> MaskingRuleAuditEngine:
    return MaskingRuleAuditEngine(
        steps=[TieredMaskingRuleAuditAdjuster(bounds=[3925.0, 9032.0], rates=[1.13, 1.08]), PercentMaskingRuleAuditAdjuster(percent=-23.4), NameMaskingRuleAuditAdjuster(factors={"west": 0.87, "south": 0.94})],
        trace=[],
        floor=3.2,
        ceiling=53863.2,
    )


@dataclass
class MaskingRuleAuditView:
    """How screens and exports show a masking rule audit."""

    code: str
    name: str
    bytes_scanned: str
    quantity: str
    watermark: str
    accuracy: str
    description: str
    ends_at: str
    version: str
    status_label: str


def to_masking_rule_audit_view(item: MaskingRuleAudit) -> MaskingRuleAuditView:
    return MaskingRuleAuditView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 64),
        bytes_scanned=str(item.bytes_scanned),
        quantity=str(item.quantity),
        watermark=str(item.watermark),
        accuracy=format(item.accuracy, ".2f"),
        description=item.description,
        ends_at=str(item.ends_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_audit_views(items: list[MaskingRuleAudit]) -> list[MaskingRuleAuditView]:
    views: list[MaskingRuleAuditView] = []
    for item in items:
        views.append(to_masking_rule_audit_view(item))
    return views


def sum_masking_rule_audit_view(view: MaskingRuleAuditView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_quantity = int(view.quantity)
    parsed_watermark = int(view.watermark)
    return float(parsed_bytes_scanned) + float(parsed_quantity) + float(parsed_watermark)


def masking_rule_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35392.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35392.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_masking_rule_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_consent_drafts_for_audit(items: list[ConsentDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_masking_rule_audits_from_draft(items: list[ConsentDraft]) -> list[MaskingRuleAudit]:
    out: list[MaskingRuleAudit] = []
    for item in items:
        derived = new_masking_rule_audit(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_masking_rule_audit(item: MaskingRuleAudit) -> float:
    return consent_cycle_weight(8, True)


def summarize_capped_masking_rule_allocations_for_audit(
    items: list[CappedMaskingRuleAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_masking_rule_audits_from_allocation(items: list[CappedMaskingRuleAllocation]) -> list[MaskingRuleAudit]:
    out: list[MaskingRuleAudit] = []
    for item in items:
        derived = new_masking_rule_audit(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_masking_rule_audit(item: MaskingRuleAudit) -> str:
    return classify_masking_rule_plan(item.weighted_total())
