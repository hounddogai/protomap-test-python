"""Adaptive rollback rollups: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveRollbackRollupStatus(StrEnum):
    """Where a adaptive rollback rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveRollbackRollup:
    """The record of a adaptive rollback rollup and its current status."""

    code: str
    name: str
    sample_rate: float
    active: bool
    threshold: float
    minimum: float
    timezone: str
    status: AdaptiveRollbackRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRollbackRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRollbackRollupStatus) -> bool:
        match self.status:
            case AdaptiveRollbackRollupStatus.OPEN:
                match next_:
                    case AdaptiveRollbackRollupStatus.RESOLVED | AdaptiveRollbackRollupStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveRollbackRollupStatus.IN_REVIEW:
                return next_ == AdaptiveRollbackRollupStatus.ARCHIVED
            case AdaptiveRollbackRollupStatus.RESOLVED:
                return next_ == AdaptiveRollbackRollupStatus.REOPENED or next_ == AdaptiveRollbackRollupStatus.ARCHIVED
            case AdaptiveRollbackRollupStatus.REOPENED:
                match next_:
                    case AdaptiveRollbackRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRollbackRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rollback rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.sample_rate * self.threshold, 2)

    def copy(self) -> AdaptiveRollbackRollup:
        return AdaptiveRollbackRollup(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            active=self.active,
            threshold=self.threshold,
            minimum=self.minimum,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_rollback_rollup(code: str, name: str) -> AdaptiveRollbackRollup:
    """Starts a adaptive rollback rollup in status open."""
    return AdaptiveRollbackRollup(
        code=code,
        name=name,
        sample_rate=0.0,
        active=False,
        threshold=0.0,
        minimum=0.0,
        timezone="",
        status=AdaptiveRollbackRollupStatus.OPEN,
    )


class AdaptiveRollbackRollupRule(Protocol):
    """A rule a adaptive rollback rollup must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRollbackRollup) -> list[str]: ...


@dataclass
class AdaptiveRollbackRollupRequiredNameRule:
    message: str

    def check(self, item: AdaptiveRollbackRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackRollupRequiredTimezoneRule:
    message: str

    def check(self, item: AdaptiveRollbackRollup) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveRollbackRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class AdaptiveRollbackRollupCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveRollbackRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveRollbackRollupCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveRollbackRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRollbackRollupValidator:
    """Runs every rule of a adaptive rollback rollup."""

    rules: list[AdaptiveRollbackRollupRule]

    def validate(self, item: AdaptiveRollbackRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRollbackRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRollbackRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rollback_rollup_validator() -> AdaptiveRollbackRollupValidator:
    return AdaptiveRollbackRollupValidator(
        rules=[AdaptiveRollbackRollupRequiredNameRule(message="adaptive rollback rollup needs an entry"), AdaptiveRollbackRollupRequiredTimezoneRule(message="adaptive rollback rollup needs this field"), AdaptiveRollbackRollupAllowedNameRule(allowed=[]), AdaptiveRollbackRollupCodePrefixRule(prefix="Q"), AdaptiveRollbackRollupCodeLengthRule(max_length=120)],
    )


class AdaptiveRollbackRollupFactor(Protocol):
    """One step of the adaptive rollback rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float: ...


@dataclass
class CapAdaptiveRollbackRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveRollbackRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveRollbackRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameAdaptiveRollbackRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveRollbackRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveRollbackRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveRollbackRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveRollbackRollupEngine:
    """Runs the adaptive rollback rollup steps in order and keeps a trace of each."""

    steps: list[AdaptiveRollbackRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveRollbackRollup) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveRollbackRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_rollback_rollup_engine(flags: Registry) -> AdaptiveRollbackRollupEngine:
    return AdaptiveRollbackRollupEngine(
        steps=[CapAdaptiveRollbackRollupAdjuster(cap=48144.0), MinimumAdaptiveRollbackRollupAdjuster(minimum=18.8), FlaggedAdaptiveRollbackRollupAdjuster(flags=flags, flag="adaptive-rollback-rollup-seasonal", percent=7.2), NameAdaptiveRollbackRollupAdjuster(factors={"west": 1.39, "central": 1.23}), RoundingAdaptiveRollbackRollupAdjuster(step=1.0), PercentAdaptiveRollbackRollupAdjuster(percent=-6.7)],
        trace=[],
        floor=3.1,
        ceiling=56173.8,
    )


@dataclass
class AdaptiveRollbackRollupView:
    """How screens and exports show a adaptive rollback rollup."""

    code_text: str
    name: str
    sample_rate: str
    active: str
    threshold: str
    minimum_text: str
    timezone_text: str
    status_label: str


def to_adaptive_rollback_rollup_view(item: AdaptiveRollbackRollup) -> AdaptiveRollbackRollupView:
    return AdaptiveRollbackRollupView(
        code_text=item.code,
        name=truncate(item.name, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        threshold=format(item.threshold, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        timezone_text=truncate(item.timezone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rollback_rollup_views(items: list[AdaptiveRollbackRollup]) -> list[AdaptiveRollbackRollupView]:
    views: list[AdaptiveRollbackRollupView] = []
    for item in items:
        views.append(to_adaptive_rollback_rollup_view(item))
    return views


def sum_adaptive_rollback_rollup_view(view: AdaptiveRollbackRollupView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_threshold = float(view.threshold)
    parsed_minimum = float(view.minimum_text)
    return parsed_sample_rate + parsed_threshold + parsed_minimum


@dataclass
class AdaptiveRollbackRollupReport:
    """Totals of adaptive rollback rollups by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_rollback_rollup_report(
    title: str,
    items: list[AdaptiveRollbackRollup],
    clock: Clock,
) -> AdaptiveRollbackRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveRollbackRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_rollback_rollup(score: float) -> str:
    """Names the band a adaptive rollback rollup score falls in."""
    if score < 7.5:
        return "minimal"
    if score < 21.8:
        return "high"
    if score < 61.0:
        return "low"
    if score < 94.5:
        return "watch"
    return "elevated"


def adaptive_rollback_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_rollback_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
