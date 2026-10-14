"""Batched exposure audits: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.allocation.pending_guardrail_budget import (
    PendingGuardrailBudget,
    normalize_pending_guardrail_budget_code,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedExposureAuditStatus(StrEnum):
    """Where a batched exposure audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedExposureAudit:
    """A batched exposure audit as the exposure team keeps it."""

    code: str
    label: str
    quantity: int
    notes: str
    sequence: int
    sample_rate: float
    budget: float
    window_days: int
    owner_id: str
    status: BatchedExposureAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposureAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedExposureAuditStatus) -> bool:
        match self.status:
            case BatchedExposureAuditStatus.IDLE:
                match next_:
                    case BatchedExposureAuditStatus.DRAINING | BatchedExposureAuditStatus.STOPPED:
                        return True
                return False
            case BatchedExposureAuditStatus.WARMING:
                match next_:
                    case BatchedExposureAuditStatus.STOPPED:
                        return True
                return False
            case BatchedExposureAuditStatus.READY:
                return next_ == BatchedExposureAuditStatus.DRAINING or next_ == BatchedExposureAuditStatus.STOPPED
            case BatchedExposureAuditStatus.DRAINING:
                match next_:
                    case BatchedExposureAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExposureAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) + self.budget, 2)

    def copy(self) -> BatchedExposureAudit:
        return BatchedExposureAudit(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            notes=self.notes,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            budget=self.budget,
            window_days=self.window_days,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_exposure_audit(code: str, label: str) -> BatchedExposureAudit:
    """Starts a batched exposure audit in status idle."""
    return BatchedExposureAudit(
        code=code,
        label=label,
        quantity=0,
        notes="",
        sequence=0,
        sample_rate=0.0,
        budget=0.0,
        window_days=0,
        owner_id="",
        status=BatchedExposureAuditStatus.IDLE,
    )


class BatchedExposureAuditRule(Protocol):
    """A rule a batched exposure audit must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExposureAudit) -> list[str]: ...


@dataclass
class BatchedExposureAuditBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedExposureAudit) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BatchedExposureAuditCodePrefixRule:
    prefix: str

    def check(self, item: BatchedExposureAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedExposureAuditRequiredCodeRule:
    message: str

    def check(self, item: BatchedExposureAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureAuditAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedExposureAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class BatchedExposureAuditRequiredNotesRule:
    message: str

    def check(self, item: BatchedExposureAudit) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureAuditSequenceRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExposureAudit) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedExposureAuditValidator:
    """Runs every rule of a batched exposure audit."""

    rules: list[BatchedExposureAuditRule]

    def validate(self, item: BatchedExposureAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedExposureAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExposureAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_exposure_audit_validator() -> BatchedExposureAuditValidator:
    return BatchedExposureAuditValidator(
        rules=[BatchedExposureAuditBudgetRangeRule(min=7.6, max=2740.9), BatchedExposureAuditCodePrefixRule(prefix="OPS"), BatchedExposureAuditRequiredCodeRule(message="batched exposure audit needs a value"), BatchedExposureAuditAllowedLabelRule(allowed=["fallback"]), BatchedExposureAuditRequiredNotesRule(message="batched exposure audit needs an entry"), BatchedExposureAuditSequenceRangeRule(min=16, max=255)],
    )


class BatchedExposureAuditModifier(Protocol):
    """One step of the batched exposure audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExposureAudit, value: float) -> float: ...


@dataclass
class LabelBatchedExposureAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedExposureAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedExposureAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExposureAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedExposureAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExposureAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedExposureAuditEngine:
    """Runs the batched exposure audit steps in order and keeps a trace of each."""

    steps: list[BatchedExposureAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedExposureAudit) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[BatchedExposureAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_exposure_audit_engine() -> BatchedExposureAuditEngine:
    return BatchedExposureAuditEngine(
        steps=[LabelBatchedExposureAuditAdjuster(factors={"online": 0.8, "south": 1.3, "east": 0.93}), CapBatchedExposureAuditAdjuster(cap=1328.0), TieredBatchedExposureAuditAdjuster(bounds=[274.0, 3113.0, 3209.0, 8179.0], rates=[1.19, 1.15, 1.03, 1.15])],
        trace=[],
        floor=2.2,
        ceiling=8132.9,
    )


@dataclass
class BatchedExposureAuditView:
    """How screens and exports show a batched exposure audit."""

    code: str
    label: str
    quantity: str
    notes: str
    sequence: str
    sample_rate: str
    budget_text: str
    window_days_text: str
    owner_id: str
    status_label: str


def to_batched_exposure_audit_view(item: BatchedExposureAudit) -> BatchedExposureAuditView:
    return BatchedExposureAuditView(
        code=item.code,
        label=truncate(item.label, 40),
        quantity=str(item.quantity),
        notes=item.notes,
        sequence=str(item.sequence),
        sample_rate=format(item.sample_rate, ".2f"),
        budget_text=format(item.budget, ".2f"),
        window_days_text=str(item.window_days),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_batched_exposure_audit_views(items: list[BatchedExposureAudit]) -> list[BatchedExposureAuditView]:
    views: list[BatchedExposureAuditView] = []
    for item in items:
        views.append(to_batched_exposure_audit_view(item))
    return views


def sum_batched_exposure_audit_view(view: BatchedExposureAuditView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_sequence = int(view.sequence)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_quantity) + float(parsed_sequence) + parsed_sample_rate


def batched_exposure_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_exposure_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_batched_exposure_audit_code(code: str) -> str:
    """Puts a batched exposure audit code in its canonical BEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEA-"):
        return clean
    return f"BEA-{clean.replace(' ', '-')}"


def summarize_pending_guardrail_budgets_for_audit(items: list[PendingGuardrailBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_batched_exposure_audits_from_budget(items: list[PendingGuardrailBudget]) -> list[BatchedExposureAudit]:
    out: list[BatchedExposureAudit] = []
    for item in items:
        derived = new_batched_exposure_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_batched_exposure_audit(item: BatchedExposureAudit) -> str:
    return normalize_pending_guardrail_budget_code(item.code)
