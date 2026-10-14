"""Lenient backfill forecasts: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.tiered_backfill_override.weighted_backfill_segment import (
    WeightedBackfillSegment,
    normalize_weighted_backfill_segment_code,
)
from acme_data.domains.ingestion.throttle.throttle_adjustment.legacy_throttle_score import (
    LegacyThrottleScore,
    legacy_throttle_score_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientBackfillForecastStatus(StrEnum):
    """Where a lenient backfill forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientBackfillForecast:
    """The record of a lenient backfill forecast and its current status."""

    code: str
    name: str
    sequence: int
    locale: str
    visible: bool
    pinned: bool
    attributes: dict[str, str]
    attempts: int
    null_ratio: float
    status: LenientBackfillForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBackfillForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientBackfillForecastStatus) -> bool:
        match self.status:
            case LenientBackfillForecastStatus.REQUESTED:
                return next_ == LenientBackfillForecastStatus.EXPIRED
            case LenientBackfillForecastStatus.GRANTED:
                match next_:
                    case LenientBackfillForecastStatus.EXPIRED:
                        return True
                return False
            case LenientBackfillForecastStatus.REVOKED:
                match next_:
                    case LenientBackfillForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientBackfillForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient backfill forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.attempts) - self.null_ratio, 2)

    def copy(self) -> LenientBackfillForecast:
        return LenientBackfillForecast(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            locale=self.locale,
            visible=self.visible,
            pinned=self.pinned,
            attributes=self.attributes,
            attempts=self.attempts,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_backfill_forecast(code: str, name: str) -> LenientBackfillForecast:
    """Starts a lenient backfill forecast in status requested."""
    return LenientBackfillForecast(
        code=code,
        name=name,
        sequence=0,
        locale="",
        visible=False,
        pinned=False,
        attributes={},
        attempts=0,
        null_ratio=0.0,
        status=LenientBackfillForecastStatus.REQUESTED,
    )


class LenientBackfillForecastRule(Protocol):
    """A rule a lenient backfill forecast must pass. Check returns its problems, or none."""

    def check(self, item: LenientBackfillForecast) -> list[str]: ...


@dataclass
class LenientBackfillForecastRequiredLocaleRule:
    message: str

    def check(self, item: LenientBackfillForecast) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBackfillForecastVisibleGuardRule:
    limit: int

    def check(self, item: LenientBackfillForecast) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class LenientBackfillForecastCodePrefixRule:
    prefix: str

    def check(self, item: LenientBackfillForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientBackfillForecastSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientBackfillForecast) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientBackfillForecastNameLengthRule:
    max_length: int

    def check(self, item: LenientBackfillForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBackfillForecastRequiredCodeRule:
    message: str

    def check(self, item: LenientBackfillForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBackfillForecastValidator:
    """Runs every rule of a lenient backfill forecast."""

    rules: list[LenientBackfillForecastRule]

    def validate(self, item: LenientBackfillForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientBackfillForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBackfillForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_backfill_forecast_validator() -> LenientBackfillForecastValidator:
    return LenientBackfillForecastValidator(
        rules=[LenientBackfillForecastRequiredLocaleRule(message="lenient backfill forecast needs a value"), LenientBackfillForecastVisibleGuardRule(limit=64), LenientBackfillForecastCodePrefixRule(prefix="Q"), LenientBackfillForecastSequenceRangeRule(min=32, max=80), LenientBackfillForecastNameLengthRule(max_length=120), LenientBackfillForecastRequiredCodeRule(message="lenient backfill forecast needs a value")],
    )


class LenientBackfillForecastStep(Protocol):
    """One step of the lenient backfill forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBackfillForecast, value: float) -> float: ...


@dataclass
class TieredLenientBackfillForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientBackfillForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientBackfillForecastNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: LenientBackfillForecast, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedLenientBackfillForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientBackfillForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleLenientBackfillForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LenientBackfillForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientBackfillForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientBackfillForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientBackfillForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientBackfillForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientBackfillForecastEngine:
    """Runs the lenient backfill forecast steps in order and keeps a trace of each."""

    steps: list[LenientBackfillForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientBackfillForecast) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[LenientBackfillForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_backfill_forecast_engine(flags: Registry) -> LenientBackfillForecastEngine:
    return LenientBackfillForecastEngine(
        steps=[TieredLenientBackfillForecastAdjuster(bounds=[73.0, 5665.0, 5762.0, 9148.0], rates=[0.93, 0.88, 0.98, 1.18]), LenientBackfillForecastNullRatioOffsetAdjuster(weight=1.28), FlaggedLenientBackfillForecastAdjuster(flags=flags, flag="lenient-backfill-forecast-pending", percent=-1.3), LocaleLenientBackfillForecastAdjuster(factors={"east": 0.73, "west": 1.14, "retail": 1.24}), RoundingLenientBackfillForecastAdjuster(step=1.0), CapLenientBackfillForecastAdjuster(cap=30343.0)],
        trace=[],
        floor=1.1,
        ceiling=80361.3,
    )


@dataclass
class LenientBackfillForecastView:
    """How screens and exports show a lenient backfill forecast."""

    code: str
    name: str
    sequence: str
    locale: str
    visible_text: str
    pinned: str
    attempts_text: str
    null_ratio: str
    status_label: str


def to_lenient_backfill_forecast_view(item: LenientBackfillForecast) -> LenientBackfillForecastView:
    return LenientBackfillForecastView(
        code=item.code,
        name=item.name,
        sequence=str(item.sequence),
        locale=item.locale,
        visible_text=f"{item.visible}",
        pinned=f"{item.pinned}",
        attempts_text=str(item.attempts),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_backfill_forecast_views(items: list[LenientBackfillForecast]) -> list[LenientBackfillForecastView]:
    views: list[LenientBackfillForecastView] = []
    for item in items:
        views.append(to_lenient_backfill_forecast_view(item))
    return views


def sum_lenient_backfill_forecast_view(view: LenientBackfillForecastView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_attempts = int(view.attempts_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_sequence) + float(parsed_attempts) + parsed_null_ratio


@dataclass
class LenientBackfillForecastReport:
    """Totals of lenient backfill forecasts by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_lenient_backfill_forecast_report(
    title: str,
    items: list[LenientBackfillForecast],
    clock: Clock,
) -> LenientBackfillForecastReport:
    groups: dict[str, list[LenientBackfillForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientBackfillForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return LenientBackfillForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_backfill_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_lenient_backfill_forecast_code(code: str) -> str:
    """Puts a lenient backfill forecast code in its canonical LBF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LBF-"):
        return clean
    return f"LBF-{clean.replace(' ', '-')}"


def lenient_backfill_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_backfill_segments_for_forecast(items: list[WeightedBackfillSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_backfill_forecasts_from_segment(
    items: list[WeightedBackfillSegment],
) -> list[LenientBackfillForecast]:
    out: list[LenientBackfillForecast] = []
    for item in items:
        derived = new_lenient_backfill_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_lenient_backfill_forecast(item: LenientBackfillForecast) -> str:
    return normalize_weighted_backfill_segment_code(item.code)


def summarize_legacy_throttle_scores_for_forecast(items: list[LegacyThrottleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_backfill_forecasts_from_score(items: list[LegacyThrottleScore]) -> list[LenientBackfillForecast]:
    out: list[LenientBackfillForecast] = []
    for item in items:
        derived = new_lenient_backfill_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_lenient_backfill_forecast(item: LenientBackfillForecast) -> str:
    return legacy_throttle_score_bucket(item.weighted_value())
