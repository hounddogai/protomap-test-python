"""Lenient certification scores: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientCertificationScoreStatus(StrEnum):
    """Where a lenient certification score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientCertificationScore:
    """The record of a lenient certification score and its current status."""

    code: str
    label: str
    ratio: float
    weight: float
    timezone: str
    row_count: int
    status: LenientCertificationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCertificationScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientCertificationScoreStatus) -> bool:
        match self.status:
            case LenientCertificationScoreStatus.IDLE:
                return next_ == LenientCertificationScoreStatus.DRAINING
            case LenientCertificationScoreStatus.WARMING:
                return next_ == LenientCertificationScoreStatus.READY or next_ == LenientCertificationScoreStatus.STOPPED
            case LenientCertificationScoreStatus.READY:
                return next_ == LenientCertificationScoreStatus.DRAINING or next_ == LenientCertificationScoreStatus.STOPPED
            case LenientCertificationScoreStatus.DRAINING:
                return next_ == LenientCertificationScoreStatus.STOPPED
        return False

    def move_to(self, next_: LenientCertificationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient certification score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient certification score'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.weight * float(self.row_count), 2)

    def copy(self) -> LenientCertificationScore:
        return LenientCertificationScore(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            weight=self.weight,
            timezone=self.timezone,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_certification_score(code: str, label: str) -> LenientCertificationScore:
    """Starts a lenient certification score in status idle."""
    return LenientCertificationScore(
        code=code,
        label=label,
        ratio=0.0,
        weight=0.0,
        timezone="",
        row_count=0,
        status=LenientCertificationScoreStatus.IDLE,
    )


class LenientCertificationScoreRule(Protocol):
    """A rule a lenient certification score must pass. Check returns its problems, or none."""

    def check(self, item: LenientCertificationScore) -> list[str]: ...


@dataclass
class LenientCertificationScoreAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: LenientCertificationScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is out of range"]
        return []


@dataclass
class LenientCertificationScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientCertificationScore) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCertificationScoreRequiredLabelRule:
    message: str

    def check(self, item: LenientCertificationScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationScoreRequiredCodeRule:
    message: str

    def check(self, item: LenientCertificationScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationScoreRequiredTimezoneRule:
    message: str

    def check(self, item: LenientCertificationScore) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCertificationScoreWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientCertificationScore) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCertificationScoreValidator:
    """Runs every rule of a lenient certification score."""

    rules: list[LenientCertificationScoreRule]

    def validate(self, item: LenientCertificationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCertificationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCertificationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_certification_score_validator() -> LenientCertificationScoreValidator:
    return LenientCertificationScoreValidator(
        rules=[LenientCertificationScoreAllowedTimezoneRule(allowed=["scheduled", "primary", "adaptive"]), LenientCertificationScoreRatioRangeRule(min=0.3, max=2246.6), LenientCertificationScoreRequiredLabelRule(message="lenient certification score needs this field"), LenientCertificationScoreRequiredCodeRule(message="lenient certification score needs this field"), LenientCertificationScoreRequiredTimezoneRule(message="lenient certification score needs a value"), LenientCertificationScoreWeightRangeRule(min=0.5, max=4050.0)],
    )


@dataclass
class LenientCertificationScoreReport:
    """Totals of lenient certification scores by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_certification_score_report(
    title: str,
    items: list[LenientCertificationScore],
    clock: Clock,
) -> LenientCertificationScoreReport:
    groups: dict[str, list[LenientCertificationScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientCertificationScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return LenientCertificationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_certification_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_lenient_certification_score_code(code: str) -> str:
    """Puts a lenient certification score code in its canonical LCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCS-"):
        return clean
    return f"LCS-{clean.replace(' ', '-')}"


def lenient_certification_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
