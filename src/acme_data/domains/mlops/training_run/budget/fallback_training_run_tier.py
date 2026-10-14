"""Fallback training run tiers: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTrainingRunTierStatus(StrEnum):
    """Where a fallback training run tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackTrainingRunTier:
    """The record of a fallback training run tier and its current status."""

    code: str
    label: str
    name: str
    margin: float
    country: str
    sample_rate: float
    score: float
    discount: float
    watermark: int
    external_ref: str
    status: FallbackTrainingRunTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTrainingRunTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackTrainingRunTierStatus) -> bool:
        match self.status:
            case FallbackTrainingRunTierStatus.CREATED:
                match next_:
                    case FallbackTrainingRunTierStatus.RETIRED:
                        return True
                return False
            case FallbackTrainingRunTierStatus.VALIDATED:
                match next_:
                    case FallbackTrainingRunTierStatus.PUBLISHED | FallbackTrainingRunTierStatus.RETIRED:
                        return True
                return False
            case FallbackTrainingRunTierStatus.PUBLISHED:
                return next_ == FallbackTrainingRunTierStatus.RETIRED
        return False

    def move_to(self, next_: FallbackTrainingRunTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback training run tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(self.discount + self.score, 2)

    def copy(self) -> FallbackTrainingRunTier:
        return FallbackTrainingRunTier(
            code=self.code,
            label=self.label,
            name=self.name,
            margin=self.margin,
            country=self.country,
            sample_rate=self.sample_rate,
            score=self.score,
            discount=self.discount,
            watermark=self.watermark,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_training_run_tier(code: str, label: str) -> FallbackTrainingRunTier:
    """Starts a fallback training run tier in status created."""
    return FallbackTrainingRunTier(
        code=code,
        label=label,
        name="",
        margin=0.0,
        country="",
        sample_rate=0.0,
        score=0.0,
        discount=0.0,
        watermark=0,
        external_ref="",
        status=FallbackTrainingRunTierStatus.CREATED,
    )


class FallbackTrainingRunTierRule(Protocol):
    """A rule a fallback training run tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTrainingRunTier) -> list[str]: ...


@dataclass
class FallbackTrainingRunTierScoreRangeRule:
    min: float
    max: float

    def check(self, item: FallbackTrainingRunTier) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class FallbackTrainingRunTierCountryLengthRule:
    max_length: int

    def check(self, item: FallbackTrainingRunTier) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTrainingRunTierRequiredCountryRule:
    message: str

    def check(self, item: FallbackTrainingRunTier) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTrainingRunTierCodeLengthRule:
    max_length: int

    def check(self, item: FallbackTrainingRunTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTrainingRunTierLabelLengthRule:
    max_length: int

    def check(self, item: FallbackTrainingRunTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTrainingRunTierValidator:
    """Runs every rule of a fallback training run tier."""

    rules: list[FallbackTrainingRunTierRule]

    def validate(self, item: FallbackTrainingRunTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackTrainingRunTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTrainingRunTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_training_run_tier_validator() -> FallbackTrainingRunTierValidator:
    return FallbackTrainingRunTierValidator(
        rules=[FallbackTrainingRunTierScoreRangeRule(min=8.4, max=3909.7), FallbackTrainingRunTierCountryLengthRule(max_length=86400), FallbackTrainingRunTierRequiredCountryRule(message="fallback training run tier needs this field"), FallbackTrainingRunTierCodeLengthRule(max_length=86400), FallbackTrainingRunTierLabelLengthRule(max_length=255)],
    )


@dataclass
class FallbackTrainingRunTierReport:
    """Totals of fallback training run tiers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_fallback_training_run_tier_report(
    title: str,
    items: list[FallbackTrainingRunTier],
    clock: Clock,
) -> FallbackTrainingRunTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackTrainingRunTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_training_run_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_fallback_training_run_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-training-run-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_training_run_tier_code(code: str) -> str:
    """Puts a fallback training run tier code in its canonical FTRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FTRT-"):
        return clean
    return f"FTRT-{clean.replace(' ', '-')}"


def fallback_training_run_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
