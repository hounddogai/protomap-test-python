"""Global audit rollups: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.capped_purpose_audit.rolling_purpose_variance import (
    normalize_rolling_purpose_variance_code,
)
from acme_data.domains.governance.purpose.capped_purpose_audit.scheduled_purpose_variance import (
    ScheduledPurposeVariance,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class GlobalAuditRollupStatus(StrEnum):
    """Where a global audit rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalAuditRollup:
    """The record of a global audit rollup and its current status."""

    code: str
    label: str
    owner_id: str
    watermark: int
    currency: str
    status: GlobalAuditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAuditRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalAuditRollupStatus) -> bool:
        match self.status:
            case GlobalAuditRollupStatus.DRAFT:
                match next_:
                    case GlobalAuditRollupStatus.ACTIVE:
                        return True
                return False
            case GlobalAuditRollupStatus.PENDING:
                return next_ == GlobalAuditRollupStatus.CLOSED
            case GlobalAuditRollupStatus.ACTIVE:
                match next_:
                    case GlobalAuditRollupStatus.SUSPENDED | GlobalAuditRollupStatus.CLOSED:
                        return True
                return False
            case GlobalAuditRollupStatus.SUSPENDED:
                match next_:
                    case GlobalAuditRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAuditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global audit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> GlobalAuditRollup:
        return GlobalAuditRollup(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            watermark=self.watermark,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_audit_rollup(code: str, label: str) -> GlobalAuditRollup:
    """Starts a global audit rollup in status draft."""
    return GlobalAuditRollup(
        code=code,
        label=label,
        owner_id="",
        watermark=0,
        currency="",
        status=GlobalAuditRollupStatus.DRAFT,
    )


class GlobalAuditRollupRule(Protocol):
    """A rule a global audit rollup must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAuditRollup) -> list[str]: ...


@dataclass
class GlobalAuditRollupAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: GlobalAuditRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is below minimum"]
        return []


@dataclass
class GlobalAuditRollupRequiredCodeRule:
    message: str

    def check(self, item: GlobalAuditRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAuditRollupRequiredLabelRule:
    message: str

    def check(self, item: GlobalAuditRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAuditRollupCurrencyLengthRule:
    max_length: int

    def check(self, item: GlobalAuditRollup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAuditRollupLabelLengthRule:
    max_length: int

    def check(self, item: GlobalAuditRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAuditRollupValidator:
    """Runs every rule of a global audit rollup."""

    rules: list[GlobalAuditRollupRule]

    def validate(self, item: GlobalAuditRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalAuditRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAuditRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_audit_rollup_validator() -> GlobalAuditRollupValidator:
    return GlobalAuditRollupValidator(
        rules=[GlobalAuditRollupAllowedOwnerIdRule(allowed=["rolling", "fallback"]), GlobalAuditRollupRequiredCodeRule(message="global audit rollup needs a value"), GlobalAuditRollupRequiredLabelRule(message="global audit rollup needs this field"), GlobalAuditRollupCurrencyLengthRule(max_length=120), GlobalAuditRollupLabelLengthRule(max_length=32)],
    )


class GlobalAuditRollupAdjuster(Protocol):
    """One step of the global audit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalAuditRollup, value: float) -> float: ...


@dataclass
class RoundingGlobalAuditRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalAuditRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalAuditRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalAuditRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalAuditRollupWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: GlobalAuditRollup, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class CapGlobalAuditRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalAuditRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalAuditRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalAuditRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalAuditRollupEngine:
    """Runs the global audit rollup steps in order and keeps a trace of each."""

    steps: list[GlobalAuditRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalAuditRollup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlobalAuditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_audit_rollup_engine(flags: Registry) -> GlobalAuditRollupEngine:
    return GlobalAuditRollupEngine(
        steps=[RoundingGlobalAuditRollupAdjuster(step=0.5), MinimumGlobalAuditRollupAdjuster(minimum=11.5), GlobalAuditRollupWatermarkOffsetAdjuster(weight=0.51), CapGlobalAuditRollupAdjuster(cap=44715.0), FlaggedGlobalAuditRollupAdjuster(flags=flags, flag="global-audit-rollup-scheduled", percent=-7.7)],
        trace=[],
        floor=1.8,
        ceiling=66590.1,
    )


@dataclass
class GlobalAuditRollupView:
    """How screens and exports show a global audit rollup."""

    code: str
    label: str
    owner_id_text: str
    watermark_text: str
    currency: str
    status_label: str


def to_global_audit_rollup_view(item: GlobalAuditRollup) -> GlobalAuditRollupView:
    return GlobalAuditRollupView(
        code=truncate(item.code, 40),
        label=item.label,
        owner_id_text=item.owner_id,
        watermark_text=str(item.watermark),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_global_audit_rollup_views(items: list[GlobalAuditRollup]) -> list[GlobalAuditRollupView]:
    views: list[GlobalAuditRollupView] = []
    for item in items:
        views.append(to_global_audit_rollup_view(item))
    return views


def sum_global_audit_rollup_view(view: GlobalAuditRollupView) -> float:
    parsed_watermark = int(view.watermark_text)
    return float(parsed_watermark)


def global_audit_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_global_audit_rollup_code(code: str) -> str:
    """Puts a global audit rollup code in its canonical GAR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GAR-"):
        return clean
    return f"GAR-{clean.replace(' ', '-')}"


def global_audit_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_scheduled_purpose_variances_for_rollup(items: list[ScheduledPurposeVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_global_audit_rollups_from_variance(items: list[ScheduledPurposeVariance]) -> list[GlobalAuditRollup]:
    out: list[GlobalAuditRollup] = []
    for item in items:
        derived = new_global_audit_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_global_audit_rollup(item: GlobalAuditRollup) -> str:
    return normalize_rolling_purpose_variance_code(item.code)
