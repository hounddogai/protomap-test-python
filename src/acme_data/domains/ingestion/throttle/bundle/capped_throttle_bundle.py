"""Capped throttle bundles: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.review.scheduled_mapping_notice import (
    ScheduledMappingNotice,
    scheduled_mapping_notice_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedThrottleBundleStatus(StrEnum):
    """Where a capped throttle bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedThrottleBundle:
    """A capped throttle bundle as the throttle team keeps it."""

    code: str
    label: str
    archived: bool
    maximum: float
    duration_minutes: int
    minimum: float
    status: CappedThrottleBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedThrottleBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedThrottleBundleStatus) -> bool:
        match self.status:
            case CappedThrottleBundleStatus.PROPOSED:
                match next_:
                    case CappedThrottleBundleStatus.WITHDRAWN:
                        return True
                return False
            case CappedThrottleBundleStatus.APPROVED:
                match next_:
                    case CappedThrottleBundleStatus.REJECTED:
                        return True
                return False
            case CappedThrottleBundleStatus.REJECTED:
                match next_:
                    case CappedThrottleBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedThrottleBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped throttle bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.maximum - self.minimum, 2)

    def copy(self) -> CappedThrottleBundle:
        return CappedThrottleBundle(
            code=self.code,
            label=self.label,
            archived=self.archived,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_throttle_bundle(code: str, label: str) -> CappedThrottleBundle:
    """Starts a capped throttle bundle in status proposed."""
    return CappedThrottleBundle(
        code=code,
        label=label,
        archived=False,
        maximum=0.0,
        duration_minutes=0,
        minimum=0.0,
        status=CappedThrottleBundleStatus.PROPOSED,
    )


class CappedThrottleBundleRule(Protocol):
    """A rule a capped throttle bundle must pass. Check returns its problems, or none."""

    def check(self, item: CappedThrottleBundle) -> list[str]: ...


@dataclass
class CappedThrottleBundleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CappedThrottleBundle) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedThrottleBundleCodeLengthRule:
    max_length: int

    def check(self, item: CappedThrottleBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedThrottleBundleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedThrottleBundle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedThrottleBundleRequiredCodeRule:
    message: str

    def check(self, item: CappedThrottleBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedThrottleBundleCodePrefixRule:
    prefix: str

    def check(self, item: CappedThrottleBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedThrottleBundleValidator:
    """Runs every rule of a capped throttle bundle."""

    rules: list[CappedThrottleBundleRule]

    def validate(self, item: CappedThrottleBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedThrottleBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedThrottleBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_throttle_bundle_validator() -> CappedThrottleBundleValidator:
    return CappedThrottleBundleValidator(
        rules=[CappedThrottleBundleMinimumRangeRule(min=9.7, max=1657.8), CappedThrottleBundleCodeLengthRule(max_length=1000), CappedThrottleBundleMaximumRangeRule(min=8.3, max=3161.6), CappedThrottleBundleRequiredCodeRule(message="capped throttle bundle needs this field"), CappedThrottleBundleCodePrefixRule(prefix="X")],
    )


class CappedThrottleBundleModifier(Protocol):
    """One step of the capped throttle bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedThrottleBundle, value: float) -> float: ...


@dataclass
class CappedThrottleBundleMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: CappedThrottleBundle, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredCappedThrottleBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedThrottleBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedThrottleBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedThrottleBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelCappedThrottleBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedThrottleBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedThrottleBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedThrottleBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedThrottleBundleEngine:
    """Runs the capped throttle bundle steps in order and keeps a trace of each."""

    steps: list[CappedThrottleBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedThrottleBundle) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedThrottleBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_throttle_bundle_engine() -> CappedThrottleBundleEngine:
    return CappedThrottleBundleEngine(
        steps=[CappedThrottleBundleMinimumOffsetAdjuster(weight=0.54), TieredCappedThrottleBundleAdjuster(bounds=[5175.0, 5566.0, 5815.0], rates=[0.81, 1.06, 1.07]), RoundingCappedThrottleBundleAdjuster(step=0.25), LabelCappedThrottleBundleAdjuster(factors={"retail": 1.11, "online": 1.14, "west": 1.13}), CapCappedThrottleBundleAdjuster(cap=1761.0)],
        trace=[],
        floor=1.7,
        ceiling=30856.8,
    )


@dataclass
class CappedThrottleBundleView:
    """How screens and exports show a capped throttle bundle."""

    code: str
    label: str
    archived: str
    maximum_text: str
    duration_minutes_text: str
    minimum: str
    status_label: str


def to_capped_throttle_bundle_view(item: CappedThrottleBundle) -> CappedThrottleBundleView:
    return CappedThrottleBundleView(
        code=truncate(item.code, 80),
        label=item.label,
        archived=f"{item.archived}",
        maximum_text=format(item.maximum, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_throttle_bundle_views(items: list[CappedThrottleBundle]) -> list[CappedThrottleBundleView]:
    views: list[CappedThrottleBundleView] = []
    for item in items:
        views.append(to_capped_throttle_bundle_view(item))
    return views


def sum_capped_throttle_bundle_view(view: CappedThrottleBundleView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_minimum = float(view.minimum)
    return parsed_maximum + float(parsed_duration_minutes) + parsed_minimum


@dataclass
class CappedThrottleBundleReport:
    """Totals of capped throttle bundles by label."""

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


def build_capped_throttle_bundle_report(
    title: str,
    items: list[CappedThrottleBundle],
    clock: Clock,
) -> CappedThrottleBundleReport:
    groups: dict[str, list[CappedThrottleBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedThrottleBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return CappedThrottleBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_capped_throttle_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-throttle-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_throttle_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_scheduled_mapping_notices_for_bundle(items: list[ScheduledMappingNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_capped_throttle_bundles_from_notice(items: list[ScheduledMappingNotice]) -> list[CappedThrottleBundle]:
    out: list[CappedThrottleBundle] = []
    for item in items:
        derived = new_capped_throttle_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_capped_throttle_bundle(item: CappedThrottleBundle) -> float:
    return scheduled_mapping_notice_weight(2, True)
