"""Legacy backfill scores: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.group.connector_batch import normalize_connector_batch_code
from acme_data.domains.ingestion.connector.group.seasonal_connector_plan import SeasonalConnectorPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyBackfillScoreStatus(StrEnum):
    """Where a legacy backfill score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyBackfillScore:
    """The record of a legacy backfill score and its current status."""

    code: str
    title: str
    description: str
    phone: str
    sequence: int
    external_ref: str
    segment: str
    status: LegacyBackfillScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBackfillScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyBackfillScoreStatus) -> bool:
        match self.status:
            case LegacyBackfillScoreStatus.CREATED:
                return next_ == LegacyBackfillScoreStatus.VALIDATED or next_ == LegacyBackfillScoreStatus.RETIRED
            case LegacyBackfillScoreStatus.VALIDATED:
                return next_ == LegacyBackfillScoreStatus.PUBLISHED
            case LegacyBackfillScoreStatus.PUBLISHED:
                match next_:
                    case LegacyBackfillScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBackfillScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy backfill score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> LegacyBackfillScore:
        return LegacyBackfillScore(
            code=self.code,
            title=self.title,
            description=self.description,
            phone=self.phone,
            sequence=self.sequence,
            external_ref=self.external_ref,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_backfill_score(code: str, title: str) -> LegacyBackfillScore:
    """Starts a legacy backfill score in status created."""
    return LegacyBackfillScore(
        code=code,
        title=title,
        description="",
        phone="",
        sequence=0,
        external_ref="",
        segment="",
        status=LegacyBackfillScoreStatus.CREATED,
    )


class LegacyBackfillScoreRule(Protocol):
    """A rule a legacy backfill score must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBackfillScore) -> list[str]: ...


@dataclass
class LegacyBackfillScoreSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyBackfillScore) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyBackfillScoreDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyBackfillScore) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBackfillScoreRequiredDescriptionRule:
    message: str

    def check(self, item: LegacyBackfillScore) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBackfillScoreRequiredTitleRule:
    message: str

    def check(self, item: LegacyBackfillScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBackfillScoreValidator:
    """Runs every rule of a legacy backfill score."""

    rules: list[LegacyBackfillScoreRule]

    def validate(self, item: LegacyBackfillScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyBackfillScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBackfillScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_backfill_score_validator() -> LegacyBackfillScoreValidator:
    return LegacyBackfillScoreValidator(
        rules=[LegacyBackfillScoreSequenceRangeRule(min=255, max=1000), LegacyBackfillScoreDescriptionLengthRule(max_length=1000), LegacyBackfillScoreRequiredDescriptionRule(message="legacy backfill score needs an entry"), LegacyBackfillScoreRequiredTitleRule(message="legacy backfill score needs an entry")],
    )


class LegacyBackfillScoreModifier(Protocol):
    """One step of the legacy backfill score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyBackfillScore, value: float) -> float: ...


@dataclass
class LegacyBackfillScoreSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LegacyBackfillScore, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingLegacyBackfillScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyBackfillScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentLegacyBackfillScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LegacyBackfillScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyBackfillScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyBackfillScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyBackfillScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyBackfillScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLegacyBackfillScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyBackfillScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyBackfillScoreEngine:
    """Runs the legacy backfill score steps in order and keeps a trace of each."""

    steps: list[LegacyBackfillScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyBackfillScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyBackfillScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_backfill_score_engine(flags: Registry) -> LegacyBackfillScoreEngine:
    return LegacyBackfillScoreEngine(
        steps=[LegacyBackfillScoreSequenceOffsetAdjuster(weight=1.1), RoundingLegacyBackfillScoreAdjuster(step=0.5), SegmentLegacyBackfillScoreAdjuster(factors={"central": 1.21, "south": 1.38}), TieredLegacyBackfillScoreAdjuster(bounds=[36.0, 2801.0], rates=[1.05, 1.17]), CapLegacyBackfillScoreAdjuster(cap=10076.0), FlaggedLegacyBackfillScoreAdjuster(flags=flags, flag="legacy-backfill-score-strict", percent=3.9)],
        trace=[],
        floor=4.6,
        ceiling=73597.1,
    )


@dataclass
class LegacyBackfillScoreReport:
    """Totals of legacy backfill scores by segment."""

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


def build_legacy_backfill_score_report(
    title: str,
    items: list[LegacyBackfillScore],
    clock: Clock,
) -> LegacyBackfillScoreReport:
    groups: dict[str, list[LegacyBackfillScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyBackfillScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyBackfillScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_backfill_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_backfill_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def legacy_backfill_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_legacy_backfill_score(score: float) -> str:
    """Names the band a legacy backfill score score falls in."""
    if score < 12.0:
        return "low"
    if score < 55.3:
        return "critical"
    if score < 60.9:
        return "medium"
    if score < 83.8:
        return "watch"
    return "ok"


def summarize_seasonal_connector_plans_for_score(items: list[SeasonalConnectorPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_legacy_backfill_scores_from_plan(items: list[SeasonalConnectorPlan]) -> list[LegacyBackfillScore]:
    out: list[LegacyBackfillScore] = []
    for item in items:
        derived = new_legacy_backfill_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_legacy_backfill_score(item: LegacyBackfillScore) -> str:
    return normalize_connector_batch_code(item.code)
