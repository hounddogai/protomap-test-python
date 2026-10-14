"""Strict profile claims: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.review.regional_expectation_score import RegionalExpectationScore
from acme_data.domains.quality.expectation.review.tiered_expectation_window import tiered_expectation_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictProfileClaimStatus(StrEnum):
    """Where a strict profile claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictProfileClaim:
    """A strict profile claim as the profile team keeps it."""

    code: str
    title: str
    threshold: float
    weight: float
    accuracy: float
    status: StrictProfileClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictProfileClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictProfileClaimStatus) -> bool:
        match self.status:
            case StrictProfileClaimStatus.OPEN:
                return next_ == StrictProfileClaimStatus.RESOLVED or next_ == StrictProfileClaimStatus.REOPENED
            case StrictProfileClaimStatus.IN_REVIEW:
                match next_:
                    case StrictProfileClaimStatus.REOPENED | StrictProfileClaimStatus.ARCHIVED:
                        return True
                return False
            case StrictProfileClaimStatus.RESOLVED:
                match next_:
                    case StrictProfileClaimStatus.ARCHIVED:
                        return True
                return False
            case StrictProfileClaimStatus.REOPENED:
                match next_:
                    case StrictProfileClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictProfileClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict profile claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict profile claim'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight - self.threshold, 2)

    def copy(self) -> StrictProfileClaim:
        return StrictProfileClaim(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            weight=self.weight,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_profile_claim(code: str, title: str) -> StrictProfileClaim:
    """Starts a strict profile claim in status open."""
    return StrictProfileClaim(
        code=code,
        title=title,
        threshold=0.0,
        weight=0.0,
        accuracy=0.0,
        status=StrictProfileClaimStatus.OPEN,
    )


class StrictProfileClaimRule(Protocol):
    """A rule a strict profile claim must pass. Check returns its problems, or none."""

    def check(self, item: StrictProfileClaim) -> list[str]: ...


@dataclass
class StrictProfileClaimTitleLengthRule:
    max_length: int

    def check(self, item: StrictProfileClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictProfileClaimCodeLengthRule:
    max_length: int

    def check(self, item: StrictProfileClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictProfileClaimThresholdRangeRule:
    min: float
    max: float

    def check(self, item: StrictProfileClaim) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class StrictProfileClaimAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StrictProfileClaim) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictProfileClaimValidator:
    """Runs every rule of a strict profile claim."""

    rules: list[StrictProfileClaimRule]

    def validate(self, item: StrictProfileClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictProfileClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictProfileClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_profile_claim_validator() -> StrictProfileClaimValidator:
    return StrictProfileClaimValidator(
        rules=[StrictProfileClaimTitleLengthRule(max_length=255), StrictProfileClaimCodeLengthRule(max_length=16), StrictProfileClaimThresholdRangeRule(min=0.9, max=1813.7), StrictProfileClaimAccuracyRangeRule(min=8.6, max=3693.2)],
    )


class StrictProfileClaimStep(Protocol):
    """One step of the strict profile claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictProfileClaim, value: float) -> float: ...


@dataclass
class MinimumStrictProfileClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictProfileClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictProfileClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictProfileClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictProfileClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictProfileClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictProfileClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictProfileClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictProfileClaimEngine:
    """Runs the strict profile claim steps in order and keeps a trace of each."""

    steps: list[StrictProfileClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictProfileClaim) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[StrictProfileClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_profile_claim_engine(flags: Registry) -> StrictProfileClaimEngine:
    return StrictProfileClaimEngine(
        steps=[MinimumStrictProfileClaimAdjuster(minimum=28.1), FlaggedStrictProfileClaimAdjuster(flags=flags, flag="strict-profile-claim-capped", percent=1.4), TieredStrictProfileClaimAdjuster(bounds=[3759.0, 5871.0, 7581.0, 8553.0], rates=[1.17, 1.02, 1.03, 0.91]), PercentStrictProfileClaimAdjuster(percent=-9.7)],
        trace=[],
        floor=2.3,
        ceiling=91694.5,
    )


@dataclass
class StrictProfileClaimView:
    """How screens and exports show a strict profile claim."""

    code: str
    title: str
    threshold: str
    weight_text: str
    accuracy: str
    status_label: str


def to_strict_profile_claim_view(item: StrictProfileClaim) -> StrictProfileClaimView:
    return StrictProfileClaimView(
        code=truncate(item.code, 40),
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        weight_text=format(item.weight, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_profile_claim_views(items: list[StrictProfileClaim]) -> list[StrictProfileClaimView]:
    views: list[StrictProfileClaimView] = []
    for item in items:
        views.append(to_strict_profile_claim_view(item))
    return views


def sum_strict_profile_claim_view(view: StrictProfileClaimView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_weight = float(view.weight_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_threshold + parsed_weight + parsed_accuracy


@dataclass
class StrictProfileClaimReport:
    """Totals of strict profile claims by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_profile_claim_report(
    title: str,
    items: list[StrictProfileClaim],
    clock: Clock,
) -> StrictProfileClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictProfileClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_profile_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_strict_profile_claim(score: float) -> str:
    """Names the band a strict profile claim score falls in."""
    if score < 25.5:
        return "watch"
    if score < 36.7:
        return "elevated"
    if score < 48.7:
        return "low"
    return "critical"


def merge_strict_profile_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_profile_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1242.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1242.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_expectation_scores_for_claim(items: list[RegionalExpectationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_profile_claims_from_score(items: list[RegionalExpectationScore]) -> list[StrictProfileClaim]:
    out: list[StrictProfileClaim] = []
    for item in items:
        derived = new_strict_profile_claim(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_strict_profile_claim(item: StrictProfileClaim) -> float:
    return tiered_expectation_window_weight(8, True)
