"""Legacy purpose agreements: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.forecast.retention_forecast import classify_retention_forecast
from acme_data.domains.governance.retention.forecast.retention_mapping import RetentionMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyPurposeAgreementStatus(StrEnum):
    """Where a legacy purpose agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyPurposeAgreement:
    """The record of a legacy purpose agreement and its current status."""

    code: str
    label: str
    source: str
    partition: str
    score: float
    visible: bool
    duration_minutes: int
    description: str
    status: LegacyPurposeAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPurposeAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyPurposeAgreementStatus) -> bool:
        match self.status:
            case LegacyPurposeAgreementStatus.PLANNED:
                match next_:
                    case LegacyPurposeAgreementStatus.COMPLETED | LegacyPurposeAgreementStatus.CANCELLED:
                        return True
                return False
            case LegacyPurposeAgreementStatus.SCHEDULED:
                match next_:
                    case LegacyPurposeAgreementStatus.COMPLETED:
                        return True
                return False
            case LegacyPurposeAgreementStatus.IN_PROGRESS:
                return next_ == LegacyPurposeAgreementStatus.COMPLETED or next_ == LegacyPurposeAgreementStatus.CANCELLED
            case LegacyPurposeAgreementStatus.COMPLETED:
                match next_:
                    case LegacyPurposeAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyPurposeAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy purpose agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy purpose agreement'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.score * float(self.duration_minutes), 2)

    def copy(self) -> LegacyPurposeAgreement:
        return LegacyPurposeAgreement(
            code=self.code,
            label=self.label,
            source=self.source,
            partition=self.partition,
            score=self.score,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_purpose_agreement(code: str, label: str) -> LegacyPurposeAgreement:
    """Starts a legacy purpose agreement in status planned."""
    return LegacyPurposeAgreement(
        code=code,
        label=label,
        source="",
        partition="",
        score=0.0,
        visible=False,
        duration_minutes=0,
        description="",
        status=LegacyPurposeAgreementStatus.PLANNED,
    )


class LegacyPurposeAgreementRule(Protocol):
    """A rule a legacy purpose agreement must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPurposeAgreement) -> list[str]: ...


@dataclass
class LegacyPurposeAgreementPartitionLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeAgreement) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeAgreementVisibleGuardRule:
    limit: float

    def check(self, item: LegacyPurposeAgreement) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class LegacyPurposeAgreementRequiredCodeRule:
    message: str

    def check(self, item: LegacyPurposeAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPurposeAgreementCodePrefixRule:
    prefix: str

    def check(self, item: LegacyPurposeAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyPurposeAgreementRequiredLabelRule:
    message: str

    def check(self, item: LegacyPurposeAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPurposeAgreementValidator:
    """Runs every rule of a legacy purpose agreement."""

    rules: list[LegacyPurposeAgreementRule]

    def validate(self, item: LegacyPurposeAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPurposeAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPurposeAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_purpose_agreement_validator() -> LegacyPurposeAgreementValidator:
    return LegacyPurposeAgreementValidator(
        rules=[LegacyPurposeAgreementPartitionLengthRule(max_length=64), LegacyPurposeAgreementVisibleGuardRule(limit=2.0), LegacyPurposeAgreementRequiredCodeRule(message="legacy purpose agreement needs an entry"), LegacyPurposeAgreementCodePrefixRule(prefix="REF"), LegacyPurposeAgreementRequiredLabelRule(message="legacy purpose agreement needs an entry")],
    )


class LegacyPurposeAgreementAdjuster(Protocol):
    """One step of the legacy purpose agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPurposeAgreement, value: float) -> float: ...


@dataclass
class RoundingLegacyPurposeAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyPurposeAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyPurposeAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyPurposeAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyPurposeAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPurposeAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyPurposeAgreementEngine:
    """Runs the legacy purpose agreement steps in order and keeps a trace of each."""

    steps: list[LegacyPurposeAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyPurposeAgreement) -> float:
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

    def evaluate_all(self, items: list[LegacyPurposeAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_purpose_agreement_engine() -> LegacyPurposeAgreementEngine:
    return LegacyPurposeAgreementEngine(
        steps=[RoundingLegacyPurposeAgreementAdjuster(step=0.5), MinimumLegacyPurposeAgreementAdjuster(minimum=48.0), PercentLegacyPurposeAgreementAdjuster(percent=-2.9)],
        trace=[],
        floor=4.2,
        ceiling=19859.6,
    )


@dataclass
class LegacyPurposeAgreementReport:
    """Totals of legacy purpose agreements by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_legacy_purpose_agreement_report(
    title: str,
    items: list[LegacyPurposeAgreement],
    clock: Clock,
) -> LegacyPurposeAgreementReport:
    groups: dict[str, list[LegacyPurposeAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyPurposeAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return LegacyPurposeAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_purpose_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_legacy_purpose_agreement(score: float) -> str:
    """Names the band a legacy purpose agreement score falls in."""
    if score < 54.0:
        return "low"
    if score < 77.5:
        return "elevated"
    if score < 90.1:
        return "medium"
    return "minimal"


def legacy_purpose_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_retention_mappings_for_agreement(items: list[RetentionMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_purpose_agreements_from_mapping(items: list[RetentionMapping]) -> list[LegacyPurposeAgreement]:
    out: list[LegacyPurposeAgreement] = []
    for item in items:
        derived = new_legacy_purpose_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_legacy_purpose_agreement(item: LegacyPurposeAgreement) -> str:
    return classify_retention_forecast(item.weighted_volume())
