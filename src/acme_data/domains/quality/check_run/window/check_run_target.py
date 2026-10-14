"""Check run targets: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.allocation.global_quarantine_allocation import (
    classify_global_quarantine_allocation,
)
from acme_data.domains.quality.quarantine.allocation.scheduled_quarantine_audit import ScheduledQuarantineAudit
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CheckRunTargetStatus(StrEnum):
    """Where a check run target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CheckRunTarget:
    """A check run target as the check run team keeps it."""

    code: str
    label: str
    reviewer: str
    segment: str
    feature_name: str
    discount: float
    accuracy: float
    duration_minutes: int
    attempts: int
    title: str
    status: CheckRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CheckRunTargetStatus) -> bool:
        match self.status:
            case CheckRunTargetStatus.PROPOSED:
                match next_:
                    case CheckRunTargetStatus.WITHDRAWN:
                        return True
                return False
            case CheckRunTargetStatus.APPROVED:
                return next_ == CheckRunTargetStatus.REJECTED
            case CheckRunTargetStatus.REJECTED:
                return next_ == CheckRunTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: CheckRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) + self.discount, 2)

    def copy(self) -> CheckRunTarget:
        return CheckRunTarget(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            segment=self.segment,
            feature_name=self.feature_name,
            discount=self.discount,
            accuracy=self.accuracy,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_check_run_target(code: str, label: str) -> CheckRunTarget:
    """Starts a check run target in status proposed."""
    return CheckRunTarget(
        code=code,
        label=label,
        reviewer="",
        segment="",
        feature_name="",
        discount=0.0,
        accuracy=0.0,
        duration_minutes=0,
        attempts=0,
        title="",
        status=CheckRunTargetStatus.PROPOSED,
    )


class CheckRunTargetRule(Protocol):
    """A rule a check run target must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunTarget) -> list[str]: ...


@dataclass
class CheckRunTargetCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunTargetReviewerLengthRule:
    max_length: int

    def check(self, item: CheckRunTarget) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunTargetDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunTarget) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class CheckRunTargetRequiredLabelRule:
    message: str

    def check(self, item: CheckRunTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunTargetValidator:
    """Runs every rule of a check run target."""

    rules: list[CheckRunTargetRule]

    def validate(self, item: CheckRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_target_validator() -> CheckRunTargetValidator:
    return CheckRunTargetValidator(
        rules=[CheckRunTargetCodePrefixRule(prefix="OPS"), CheckRunTargetReviewerLengthRule(max_length=16), CheckRunTargetDiscountRangeRule(min=1.9, max=1250.7), CheckRunTargetRequiredLabelRule(message="check run target needs a value")],
    )


class CheckRunTargetModifier(Protocol):
    """One step of the check run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunTarget, value: float) -> float: ...


@dataclass
class RoundingCheckRunTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCheckRunTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCheckRunTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentCheckRunTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: CheckRunTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CheckRunTargetEngine:
    """Runs the check run target steps in order and keeps a trace of each."""

    steps: list[CheckRunTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CheckRunTarget) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_check_run_target_engine(flags: Registry) -> CheckRunTargetEngine:
    return CheckRunTargetEngine(
        steps=[RoundingCheckRunTargetAdjuster(step=0.05), FlaggedCheckRunTargetAdjuster(flags=flags, flag="check-run-target-weighted", percent=6.1), MinimumCheckRunTargetAdjuster(minimum=31.3), SegmentCheckRunTargetAdjuster(factors={"retail": 1.24})],
        trace=[],
        floor=4.6,
        ceiling=65054.9,
    )


@dataclass
class CheckRunTargetView:
    """How screens and exports show a check run target."""

    code: str
    label: str
    reviewer_text: str
    segment: str
    feature_name: str
    discount_text: str
    accuracy: str
    duration_minutes: str
    attempts: str
    title: str
    status_label: str


def to_check_run_target_view(item: CheckRunTarget) -> CheckRunTargetView:
    return CheckRunTargetView(
        code=item.code,
        label=item.label,
        reviewer_text=item.reviewer,
        segment=item.segment,
        feature_name=truncate(item.feature_name, 120),
        discount_text=format(item.discount, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        duration_minutes=str(item.duration_minutes),
        attempts=str(item.attempts),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_target_views(items: list[CheckRunTarget]) -> list[CheckRunTargetView]:
    views: list[CheckRunTargetView] = []
    for item in items:
        views.append(to_check_run_target_view(item))
    return views


def sum_check_run_target_view(view: CheckRunTargetView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_discount + parsed_accuracy + float(parsed_duration_minutes)


def merge_check_run_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_check_run_target_code(code: str) -> str:
    """Puts a check run target code in its canonical CRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRT-"):
        return clean
    return f"CRT-{clean.replace(' ', '-')}"


def check_run_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67895.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67895.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_quarantine_audits_for_target(items: list[ScheduledQuarantineAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_check_run_targets_from_audit(items: list[ScheduledQuarantineAudit]) -> list[CheckRunTarget]:
    out: list[CheckRunTarget] = []
    for item in items:
        derived = new_check_run_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_check_run_target(item: CheckRunTarget) -> str:
    return classify_global_quarantine_allocation(item.projected_value())
