"""Fallback backfill estimates: the record, its validation rules, reports, and policies."""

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


class FallbackBackfillEstimateStatus(StrEnum):
    """Where a fallback backfill estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackBackfillEstimate:
    """The record of a fallback backfill estimate and its current status."""

    code: str
    label: str
    summary: str
    sequence: int
    bytes_scanned: int
    margin: float
    owner_team: str
    region: str
    unit: str
    ceiling: float
    rate: float
    status: FallbackBackfillEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBackfillEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackBackfillEstimateStatus) -> bool:
        match self.status:
            case FallbackBackfillEstimateStatus.REQUESTED:
                match next_:
                    case FallbackBackfillEstimateStatus.GRANTED | FallbackBackfillEstimateStatus.EXPIRED:
                        return True
                return False
            case FallbackBackfillEstimateStatus.GRANTED:
                return next_ == FallbackBackfillEstimateStatus.REVOKED or next_ == FallbackBackfillEstimateStatus.EXPIRED
            case FallbackBackfillEstimateStatus.REVOKED:
                return next_ == FallbackBackfillEstimateStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackBackfillEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback backfill estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback backfill estimate'} {self.code}"

    def net_total(self) -> float:
        return round(self.rate - self.ceiling, 2)

    def copy(self) -> FallbackBackfillEstimate:
        return FallbackBackfillEstimate(
            code=self.code,
            label=self.label,
            summary=self.summary,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            owner_team=self.owner_team,
            region=self.region,
            unit=self.unit,
            ceiling=self.ceiling,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_backfill_estimate(code: str, label: str) -> FallbackBackfillEstimate:
    """Starts a fallback backfill estimate in status requested."""
    return FallbackBackfillEstimate(
        code=code,
        label=label,
        summary="",
        sequence=0,
        bytes_scanned=0,
        margin=0.0,
        owner_team="",
        region="",
        unit="",
        ceiling=0.0,
        rate=0.0,
        status=FallbackBackfillEstimateStatus.REQUESTED,
    )


class FallbackBackfillEstimateRule(Protocol):
    """A rule a fallback backfill estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBackfillEstimate) -> list[str]: ...


@dataclass
class FallbackBackfillEstimateRequiredSummaryRule:
    message: str

    def check(self, item: FallbackBackfillEstimate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBackfillEstimateCodeLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillEstimateBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBackfillEstimate) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class FallbackBackfillEstimateSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBackfillEstimate) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBackfillEstimateRequiredOwnerTeamRule:
    message: str

    def check(self, item: FallbackBackfillEstimate) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBackfillEstimateOwnerTeamLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillEstimate) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillEstimateValidator:
    """Runs every rule of a fallback backfill estimate."""

    rules: list[FallbackBackfillEstimateRule]

    def validate(self, item: FallbackBackfillEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackBackfillEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBackfillEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_backfill_estimate_validator() -> FallbackBackfillEstimateValidator:
    return FallbackBackfillEstimateValidator(
        rules=[FallbackBackfillEstimateRequiredSummaryRule(message="fallback backfill estimate needs this field"), FallbackBackfillEstimateCodeLengthRule(max_length=1000), FallbackBackfillEstimateBytesScannedRangeRule(min=16, max=1000), FallbackBackfillEstimateSequenceRangeRule(min=3600, max=3600), FallbackBackfillEstimateRequiredOwnerTeamRule(message="fallback backfill estimate needs this field"), FallbackBackfillEstimateOwnerTeamLengthRule(max_length=86400)],
    )


@dataclass
class FallbackBackfillEstimateReport:
    """Totals of fallback backfill estimates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_fallback_backfill_estimate_report(
    title: str,
    items: list[FallbackBackfillEstimate],
    clock: Clock,
) -> FallbackBackfillEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackBackfillEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_backfill_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75839.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75839.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_backfill_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-backfill-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_backfill_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_fallback_backfill_estimate(score: float) -> str:
    """Names the band a fallback backfill estimate score falls in."""
    if score < 39.6:
        return "watch"
    if score < 76.7:
        return "high"
    return "minimal"
