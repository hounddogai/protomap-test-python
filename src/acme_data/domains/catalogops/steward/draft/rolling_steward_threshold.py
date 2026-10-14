"""Rolling steward thresholds: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.default_policy_window.regional_tag_policy_window import (
    RegionalTagPolicyWindow,
    regional_tag_policy_window_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingStewardThresholdStatus(StrEnum):
    """Where a rolling steward threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingStewardThreshold:
    """A rolling steward threshold. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    job_id: str
    active: bool
    phone: str
    status: RollingStewardThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStewardThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingStewardThresholdStatus) -> bool:
        match self.status:
            case RollingStewardThresholdStatus.CREATED:
                match next_:
                    case RollingStewardThresholdStatus.VALIDATED:
                        return True
                return False
            case RollingStewardThresholdStatus.VALIDATED:
                return next_ == RollingStewardThresholdStatus.PUBLISHED or next_ == RollingStewardThresholdStatus.RETIRED
            case RollingStewardThresholdStatus.PUBLISHED:
                return next_ == RollingStewardThresholdStatus.RETIRED
        return False

    def move_to(self, next_: RollingStewardThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling steward threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> RollingStewardThreshold:
        return RollingStewardThreshold(
            code=self.code,
            label=self.label,
            version=self.version,
            job_id=self.job_id,
            active=self.active,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_steward_threshold(code: str, label: str) -> RollingStewardThreshold:
    """Starts a rolling steward threshold in status created."""
    return RollingStewardThreshold(
        code=code,
        label=label,
        version=0,
        job_id="",
        active=False,
        phone="",
        status=RollingStewardThresholdStatus.CREATED,
    )


class RollingStewardThresholdRule(Protocol):
    """A rule a rolling steward threshold must pass. Check returns its problems, or none."""

    def check(self, item: RollingStewardThreshold) -> list[str]: ...


@dataclass
class RollingStewardThresholdActiveGuardRule:
    limit: int

    def check(self, item: RollingStewardThreshold) -> list[str]:
        if item.active and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while active"]
        return []


@dataclass
class RollingStewardThresholdLabelLengthRule:
    max_length: int

    def check(self, item: RollingStewardThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStewardThresholdCodePrefixRule:
    prefix: str

    def check(self, item: RollingStewardThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingStewardThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingStewardThreshold) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RollingStewardThresholdCodeLengthRule:
    max_length: int

    def check(self, item: RollingStewardThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStewardThresholdValidator:
    """Runs every rule of a rolling steward threshold."""

    rules: list[RollingStewardThresholdRule]

    def validate(self, item: RollingStewardThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingStewardThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStewardThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_steward_threshold_validator() -> RollingStewardThresholdValidator:
    return RollingStewardThresholdValidator(
        rules=[RollingStewardThresholdActiveGuardRule(limit=3600), RollingStewardThresholdLabelLengthRule(max_length=80), RollingStewardThresholdCodePrefixRule(prefix="OPS"), RollingStewardThresholdVersionRangeRule(min=32, max=32), RollingStewardThresholdCodeLengthRule(max_length=255)],
    )


class RollingStewardThresholdAdjuster(Protocol):
    """One step of the rolling steward threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStewardThreshold, value: float) -> float: ...


@dataclass
class RollingStewardThresholdVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RollingStewardThreshold, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedRollingStewardThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingStewardThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingStewardThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingStewardThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingStewardThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingStewardThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingStewardThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingStewardThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRollingStewardThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingStewardThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingStewardThresholdEngine:
    """Runs the rolling steward threshold steps in order and keeps a trace of each."""

    steps: list[RollingStewardThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingStewardThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingStewardThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_steward_threshold_engine(flags: Registry) -> RollingStewardThresholdEngine:
    return RollingStewardThresholdEngine(
        steps=[RollingStewardThresholdVersionOffsetAdjuster(weight=0.01), FlaggedRollingStewardThresholdAdjuster(flags=flags, flag="rolling-steward-threshold-strict", percent=9.5), TieredRollingStewardThresholdAdjuster(bounds=[38.0, 319.0, 3647.0], rates=[0.84, 1.18, 0.96]), CapRollingStewardThresholdAdjuster(cap=21666.0), RoundingRollingStewardThresholdAdjuster(step=0.25), LabelRollingStewardThresholdAdjuster(factors={"east": 1.31})],
        trace=[],
        floor=0.5,
        ceiling=73000.0,
    )


@dataclass
class RollingStewardThresholdReport:
    """Totals of rolling steward thresholds by label."""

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


def build_rolling_steward_threshold_report(
    title: str,
    items: list[RollingStewardThreshold],
    clock: Clock,
) -> RollingStewardThresholdReport:
    groups: dict[str, list[RollingStewardThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingStewardThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingStewardThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_steward_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_steward_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def rolling_steward_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64542.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64542.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_steward_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_tag_policy_windows_for_threshold(items: list[RegionalTagPolicyWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_rolling_steward_thresholds_from_window(
    items: list[RegionalTagPolicyWindow],
) -> list[RollingStewardThreshold]:
    out: list[RollingStewardThreshold] = []
    for item in items:
        derived = new_rolling_steward_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_rolling_steward_threshold(item: RollingStewardThreshold) -> float:
    return regional_tag_policy_window_weight(1, True)
