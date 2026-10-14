"""Guardrail estimates: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.draft.metric_draft import normalize_metric_draft_code
from acme_data.domains.experimentation.metric.draft.metric_reservation import MetricReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailEstimateStatus(StrEnum):
    """Where a guardrail estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailEstimate:
    """The record of a guardrail estimate and its current status."""

    code: str
    name: str
    attempts: int
    phone: str
    batch_size: int
    model_id: str
    version: int
    status: GuardrailEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailEstimateStatus) -> bool:
        match self.status:
            case GuardrailEstimateStatus.PLANNED:
                return next_ == GuardrailEstimateStatus.CANCELLED
            case GuardrailEstimateStatus.SCHEDULED:
                return next_ == GuardrailEstimateStatus.IN_PROGRESS
            case GuardrailEstimateStatus.IN_PROGRESS:
                match next_:
                    case GuardrailEstimateStatus.COMPLETED | GuardrailEstimateStatus.CANCELLED:
                        return True
                return False
            case GuardrailEstimateStatus.COMPLETED:
                return next_ == GuardrailEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: GuardrailEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'guardrail estimate'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.batch_size) - float(self.attempts), 2)

    def copy(self) -> GuardrailEstimate:
        return GuardrailEstimate(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            phone=self.phone,
            batch_size=self.batch_size,
            model_id=self.model_id,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_estimate(code: str, name: str) -> GuardrailEstimate:
    """Starts a guardrail estimate in status planned."""
    return GuardrailEstimate(
        code=code,
        name=name,
        attempts=0,
        phone="",
        batch_size=0,
        model_id="",
        version=0,
        status=GuardrailEstimateStatus.PLANNED,
    )


class GuardrailEstimateRule(Protocol):
    """A rule a guardrail estimate must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailEstimate) -> list[str]: ...


@dataclass
class GuardrailEstimateBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailEstimate) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class GuardrailEstimateRequiredPhoneRule:
    message: str

    def check(self, item: GuardrailEstimate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailEstimateModelIdLengthRule:
    max_length: int

    def check(self, item: GuardrailEstimate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailEstimatePhoneLengthRule:
    max_length: int

    def check(self, item: GuardrailEstimate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailEstimateValidator:
    """Runs every rule of a guardrail estimate."""

    rules: list[GuardrailEstimateRule]

    def validate(self, item: GuardrailEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_estimate_validator() -> GuardrailEstimateValidator:
    return GuardrailEstimateValidator(
        rules=[GuardrailEstimateBatchSizeRangeRule(min=86400, max=86400), GuardrailEstimateRequiredPhoneRule(message="guardrail estimate needs a value"), GuardrailEstimateModelIdLengthRule(max_length=3600), GuardrailEstimatePhoneLengthRule(max_length=32)],
    )


@dataclass
class GuardrailEstimateView:
    """How screens and exports show a guardrail estimate."""

    code: str
    name_text: str
    attempts: str
    phone: str
    batch_size: str
    model_id_text: str
    version_text: str
    status_label: str


def to_guardrail_estimate_view(item: GuardrailEstimate) -> GuardrailEstimateView:
    return GuardrailEstimateView(
        code=item.code,
        name_text=item.name,
        attempts=str(item.attempts),
        phone=item.phone,
        batch_size=str(item.batch_size),
        model_id_text=item.model_id,
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_estimate_views(items: list[GuardrailEstimate]) -> list[GuardrailEstimateView]:
    views: list[GuardrailEstimateView] = []
    for item in items:
        views.append(to_guardrail_estimate_view(item))
    return views


def sum_guardrail_estimate_view(view: GuardrailEstimateView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_batch_size = int(view.batch_size)
    parsed_version = int(view.version_text)
    return float(parsed_attempts) + float(parsed_batch_size) + float(parsed_version)


@dataclass
class GuardrailEstimateReport:
    """Totals of guardrail estimates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_guardrail_estimate_report(
    title: str,
    items: list[GuardrailEstimate],
    clock: Clock,
) -> GuardrailEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def guardrail_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_guardrail_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_guardrail_estimate(score: float) -> str:
    """Names the band a guardrail estimate score falls in."""
    if score < 25.2:
        return "high"
    if score < 45.0:
        return "minimal"
    if score < 51.1:
        return "elevated"
    return "critical"


def summarize_metric_reservations_for_estimate(items: list[MetricReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_guardrail_estimates_from_reservation(items: list[MetricReservation]) -> list[GuardrailEstimate]:
    out: list[GuardrailEstimate] = []
    for item in items:
        derived = new_guardrail_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_guardrail_estimate(item: GuardrailEstimate) -> str:
    return normalize_metric_draft_code(item.code)
