"""Manual variant reviews: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualVariantReviewStatus(StrEnum):
    """Where a manual variant review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualVariantReview:
    """A manual variant review as the variant team keeps it."""

    code: str
    label: str
    description: str
    segment: str
    active: bool
    duration_minutes: int
    schema_version: int
    freshness_hours: int
    status: ManualVariantReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualVariantReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualVariantReviewStatus) -> bool:
        match self.status:
            case ManualVariantReviewStatus.IDLE:
                return next_ == ManualVariantReviewStatus.DRAINING or next_ == ManualVariantReviewStatus.STOPPED
            case ManualVariantReviewStatus.WARMING:
                match next_:
                    case ManualVariantReviewStatus.STOPPED:
                        return True
                return False
            case ManualVariantReviewStatus.READY:
                return next_ == ManualVariantReviewStatus.DRAINING or next_ == ManualVariantReviewStatus.STOPPED
            case ManualVariantReviewStatus.DRAINING:
                return next_ == ManualVariantReviewStatus.STOPPED
        return False

    def move_to(self, next_: ManualVariantReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual variant review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.freshness_hours) - float(self.duration_minutes), 2)

    def copy(self) -> ManualVariantReview:
        return ManualVariantReview(
            code=self.code,
            label=self.label,
            description=self.description,
            segment=self.segment,
            active=self.active,
            duration_minutes=self.duration_minutes,
            schema_version=self.schema_version,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_variant_review(code: str, label: str) -> ManualVariantReview:
    """Starts a manual variant review in status idle."""
    return ManualVariantReview(
        code=code,
        label=label,
        description="",
        segment="",
        active=False,
        duration_minutes=0,
        schema_version=0,
        freshness_hours=0,
        status=ManualVariantReviewStatus.IDLE,
    )


class ManualVariantReviewRule(Protocol):
    """A rule a manual variant review must pass. Check returns its problems, or none."""

    def check(self, item: ManualVariantReview) -> list[str]: ...


@dataclass
class ManualVariantReviewLabelLengthRule:
    max_length: int

    def check(self, item: ManualVariantReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantReviewRequiredLabelRule:
    message: str

    def check(self, item: ManualVariantReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantReviewCodePrefixRule:
    prefix: str

    def check(self, item: ManualVariantReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualVariantReviewSegmentLengthRule:
    max_length: int

    def check(self, item: ManualVariantReview) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantReviewActiveGuardRule:
    limit: int

    def check(self, item: ManualVariantReview) -> list[str]:
        if item.active and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualVariantReviewRequiredCodeRule:
    message: str

    def check(self, item: ManualVariantReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantReviewValidator:
    """Runs every rule of a manual variant review."""

    rules: list[ManualVariantReviewRule]

    def validate(self, item: ManualVariantReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualVariantReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualVariantReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_variant_review_validator() -> ManualVariantReviewValidator:
    return ManualVariantReviewValidator(
        rules=[ManualVariantReviewLabelLengthRule(max_length=255), ManualVariantReviewRequiredLabelRule(message="manual variant review needs a value"), ManualVariantReviewCodePrefixRule(prefix="Q"), ManualVariantReviewSegmentLengthRule(max_length=120), ManualVariantReviewActiveGuardRule(limit=255), ManualVariantReviewRequiredCodeRule(message="manual variant review needs a value")],
    )


class ManualVariantReviewFactor(Protocol):
    """One step of the manual variant review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualVariantReview, value: float) -> float: ...


@dataclass
class SegmentManualVariantReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ManualVariantReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualVariantReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualVariantReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualVariantReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualVariantReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualVariantReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualVariantReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualVariantReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualVariantReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualVariantReviewEngine:
    """Runs the manual variant review steps in order and keeps a trace of each."""

    steps: list[ManualVariantReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualVariantReview) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualVariantReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_variant_review_engine(flags: Registry) -> ManualVariantReviewEngine:
    return ManualVariantReviewEngine(
        steps=[SegmentManualVariantReviewAdjuster(factors={"west": 0.98, "east": 1.18, "south": 1.4}), FlaggedManualVariantReviewAdjuster(flags=flags, flag="manual-variant-review-lenient", percent=6.5), MinimumManualVariantReviewAdjuster(minimum=39.1), PercentManualVariantReviewAdjuster(percent=-5.1), RoundingManualVariantReviewAdjuster(step=0.05)],
        trace=[],
        floor=2.6,
        ceiling=43770.3,
    )


@dataclass
class ManualVariantReviewReport:
    """Totals of manual variant reviews by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_manual_variant_review_report(
    title: str,
    items: list[ManualVariantReview],
    clock: Clock,
) -> ManualVariantReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualVariantReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_variant_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_variant_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_variant_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34767.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_variant_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
