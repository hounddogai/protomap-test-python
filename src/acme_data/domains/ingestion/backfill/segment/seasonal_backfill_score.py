"""Seasonal backfill scores: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalBackfillScoreStatus(StrEnum):
    """Where a seasonal backfill score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalBackfillScore:
    """One seasonal backfill score, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    bytes_scanned: int
    null_ratio: float
    created_at: int
    retries: int
    phone: str
    source: str
    status: SeasonalBackfillScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBackfillScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBackfillScoreStatus) -> bool:
        match self.status:
            case SeasonalBackfillScoreStatus.IDLE:
                return next_ == SeasonalBackfillScoreStatus.READY or next_ == SeasonalBackfillScoreStatus.STOPPED
            case SeasonalBackfillScoreStatus.WARMING:
                return next_ == SeasonalBackfillScoreStatus.DRAINING
            case SeasonalBackfillScoreStatus.READY:
                match next_:
                    case SeasonalBackfillScoreStatus.STOPPED:
                        return True
                return False
            case SeasonalBackfillScoreStatus.DRAINING:
                return next_ == SeasonalBackfillScoreStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalBackfillScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal backfill score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(self.null_ratio + float(self.bytes_scanned), 2)

    def copy(self) -> SeasonalBackfillScore:
        return SeasonalBackfillScore(
            code=self.code,
            label=self.label,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            retries=self.retries,
            phone=self.phone,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_backfill_score(code: str, label: str) -> SeasonalBackfillScore:
    """Starts a seasonal backfill score in status idle."""
    return SeasonalBackfillScore(
        code=code,
        label=label,
        region="",
        bytes_scanned=0,
        null_ratio=0.0,
        created_at=0,
        retries=0,
        phone="",
        source="",
        status=SeasonalBackfillScoreStatus.IDLE,
    )


class SeasonalBackfillScoreRule(Protocol):
    """A rule a seasonal backfill score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBackfillScore) -> list[str]: ...


@dataclass
class SeasonalBackfillScoreCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalBackfillScore) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalBackfillScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalBackfillScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class SeasonalBackfillScoreRequiredLabelRule:
    message: str

    def check(self, item: SeasonalBackfillScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBackfillScoreValidator:
    """Runs every rule of a seasonal backfill score."""

    rules: list[SeasonalBackfillScoreRule]

    def validate(self, item: SeasonalBackfillScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalBackfillScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBackfillScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_backfill_score_validator() -> SeasonalBackfillScoreValidator:
    return SeasonalBackfillScoreValidator(
        rules=[SeasonalBackfillScoreCreatedAtRangeRule(min=32, max=120), SeasonalBackfillScoreAllowedCodeRule(allowed=["strict"]), SeasonalBackfillScoreRequiredLabelRule(message="seasonal backfill score needs this field")],
    )


class SeasonalBackfillScoreFactor(Protocol):
    """One step of the seasonal backfill score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalBackfillScore, value: float) -> float: ...


@dataclass
class PercentSeasonalBackfillScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalBackfillScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalBackfillScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalBackfillScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionSeasonalBackfillScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalBackfillScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalBackfillScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalBackfillScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalBackfillScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalBackfillScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalBackfillScoreEngine:
    """Runs the seasonal backfill score steps in order and keeps a trace of each."""

    steps: list[SeasonalBackfillScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalBackfillScore) -> float:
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

    def evaluate_all(self, items: list[SeasonalBackfillScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_backfill_score_engine(flags: Registry) -> SeasonalBackfillScoreEngine:
    return SeasonalBackfillScoreEngine(
        steps=[PercentSeasonalBackfillScoreAdjuster(percent=13.2), MinimumSeasonalBackfillScoreAdjuster(minimum=33.8), RegionSeasonalBackfillScoreAdjuster(factors={"central": 1.26, "north": 0.9, "south": 0.86}), FlaggedSeasonalBackfillScoreAdjuster(flags=flags, flag="seasonal-backfill-score-lenient", percent=-3.8), RoundingSeasonalBackfillScoreAdjuster(step=0.5)],
        trace=[],
        floor=0.7,
        ceiling=85941.5,
    )


@dataclass
class SeasonalBackfillScoreReport:
    """Totals of seasonal backfill scores by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_backfill_score_report(
    title: str,
    items: list[SeasonalBackfillScore],
    clock: Clock,
) -> SeasonalBackfillScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalBackfillScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_backfill_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def seasonal_backfill_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_backfill_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
