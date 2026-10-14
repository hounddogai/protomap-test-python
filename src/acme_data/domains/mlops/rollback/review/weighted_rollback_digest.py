"""Weighted rollback digests: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.digest.adaptive_rollback_rollup import AdaptiveRollbackRollup
from acme_data.domains.mlops.rollback.digest.capped_rollback_profile import classify_capped_rollback_profile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedRollbackDigestStatus(StrEnum):
    """Where a weighted rollback digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedRollbackDigest:
    """One weighted rollback digest, with what the planners need to act on it."""

    code: str
    label: str
    limit: int
    freshness_hours: int
    currency: str
    ceiling: float
    summary: str
    retries: int
    row_count: int
    job_id: str
    segment: str
    status: WeightedRollbackDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRollbackDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedRollbackDigestStatus) -> bool:
        match self.status:
            case WeightedRollbackDigestStatus.PROPOSED:
                return next_ == WeightedRollbackDigestStatus.APPROVED
            case WeightedRollbackDigestStatus.APPROVED:
                return next_ == WeightedRollbackDigestStatus.REJECTED or next_ == WeightedRollbackDigestStatus.WITHDRAWN
            case WeightedRollbackDigestStatus.REJECTED:
                match next_:
                    case WeightedRollbackDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRollbackDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rollback digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted rollback digest'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * self.ceiling, 2)

    def copy(self) -> WeightedRollbackDigest:
        return WeightedRollbackDigest(
            code=self.code,
            label=self.label,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            currency=self.currency,
            ceiling=self.ceiling,
            summary=self.summary,
            retries=self.retries,
            row_count=self.row_count,
            job_id=self.job_id,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_rollback_digest(code: str, label: str) -> WeightedRollbackDigest:
    """Starts a weighted rollback digest in status proposed."""
    return WeightedRollbackDigest(
        code=code,
        label=label,
        limit=0,
        freshness_hours=0,
        currency="",
        ceiling=0.0,
        summary="",
        retries=0,
        row_count=0,
        job_id="",
        segment="",
        status=WeightedRollbackDigestStatus.PROPOSED,
    )


class WeightedRollbackDigestRule(Protocol):
    """A rule a weighted rollback digest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRollbackDigest) -> list[str]: ...


@dataclass
class WeightedRollbackDigestCurrencyLengthRule:
    max_length: int

    def check(self, item: WeightedRollbackDigest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRollbackDigestSummaryLengthRule:
    max_length: int

    def check(self, item: WeightedRollbackDigest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRollbackDigestCodeLengthRule:
    max_length: int

    def check(self, item: WeightedRollbackDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRollbackDigestRequiredLabelRule:
    message: str

    def check(self, item: WeightedRollbackDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRollbackDigestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedRollbackDigest) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedRollbackDigestAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: WeightedRollbackDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is out of range"]
        return []


@dataclass
class WeightedRollbackDigestValidator:
    """Runs every rule of a weighted rollback digest."""

    rules: list[WeightedRollbackDigestRule]

    def validate(self, item: WeightedRollbackDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedRollbackDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRollbackDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rollback_digest_validator() -> WeightedRollbackDigestValidator:
    return WeightedRollbackDigestValidator(
        rules=[WeightedRollbackDigestCurrencyLengthRule(max_length=32), WeightedRollbackDigestSummaryLengthRule(max_length=86400), WeightedRollbackDigestCodeLengthRule(max_length=86400), WeightedRollbackDigestRequiredLabelRule(message="weighted rollback digest needs a value"), WeightedRollbackDigestCeilingRangeRule(min=5.5, max=1969.4), WeightedRollbackDigestAllowedSummaryRule(allowed=[])],
    )


class WeightedRollbackDigestModifier(Protocol):
    """One step of the weighted rollback digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRollbackDigest, value: float) -> float: ...


@dataclass
class WeightedRollbackDigestRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: WeightedRollbackDigest, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumWeightedRollbackDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedRollbackDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedRollbackDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedRollbackDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedRollbackDigestEngine:
    """Runs the weighted rollback digest steps in order and keeps a trace of each."""

    steps: list[WeightedRollbackDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedRollbackDigest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[WeightedRollbackDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_rollback_digest_engine(flags: Registry) -> WeightedRollbackDigestEngine:
    return WeightedRollbackDigestEngine(
        steps=[WeightedRollbackDigestRetriesOffsetAdjuster(weight=1.51), MinimumWeightedRollbackDigestAdjuster(minimum=4.7), FlaggedWeightedRollbackDigestAdjuster(flags=flags, flag="weighted-rollback-digest-adaptive", percent=-1.1)],
        trace=[],
        floor=1.4,
        ceiling=96309.0,
    )


@dataclass
class WeightedRollbackDigestReport:
    """Totals of weighted rollback digests by segment."""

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


def build_weighted_rollback_digest_report(
    title: str,
    items: list[WeightedRollbackDigest],
    clock: Clock,
) -> WeightedRollbackDigestReport:
    groups: dict[str, list[WeightedRollbackDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedRollbackDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return WeightedRollbackDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_rollback_digest(score: float) -> str:
    """Names the band a weighted rollback digest score falls in."""
    if score < 2.2:
        return "medium"
    if score < 47.2:
        return "ok"
    return "high"


def weighted_rollback_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_adaptive_rollback_rollups_for_digest(items: list[AdaptiveRollbackRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_weighted_rollback_digests_from_rollup(
    items: list[AdaptiveRollbackRollup],
) -> list[WeightedRollbackDigest]:
    out: list[WeightedRollbackDigest] = []
    for item in items:
        derived = new_weighted_rollback_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_weighted_rollback_digest(item: WeightedRollbackDigest) -> str:
    return classify_capped_rollback_profile(item.effective_volume())
