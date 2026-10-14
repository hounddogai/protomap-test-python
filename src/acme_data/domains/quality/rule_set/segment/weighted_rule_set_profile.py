"""Weighted rule set profiles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedRuleSetProfileStatus(StrEnum):
    """Where a weighted rule set profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedRuleSetProfile:
    """A weighted rule set profile. Its code is unique within a tenant."""

    code: str
    label: str
    pinned: bool
    title: str
    tags: list[str]
    attempts: int
    status: WeightedRuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRuleSetProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedRuleSetProfileStatus) -> bool:
        match self.status:
            case WeightedRuleSetProfileStatus.PROPOSED:
                return next_ == WeightedRuleSetProfileStatus.APPROVED or next_ == WeightedRuleSetProfileStatus.WITHDRAWN
            case WeightedRuleSetProfileStatus.APPROVED:
                return next_ == WeightedRuleSetProfileStatus.REJECTED or next_ == WeightedRuleSetProfileStatus.WITHDRAWN
            case WeightedRuleSetProfileStatus.REJECTED:
                match next_:
                    case WeightedRuleSetProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> WeightedRuleSetProfile:
        return WeightedRuleSetProfile(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            title=self.title,
            tags=self.tags,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_rule_set_profile(code: str, label: str) -> WeightedRuleSetProfile:
    """Starts a weighted rule set profile in status proposed."""
    return WeightedRuleSetProfile(
        code=code,
        label=label,
        pinned=False,
        title="",
        tags=[],
        attempts=0,
        status=WeightedRuleSetProfileStatus.PROPOSED,
    )


class WeightedRuleSetProfileRule(Protocol):
    """A rule a weighted rule set profile must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRuleSetProfile) -> list[str]: ...


@dataclass
class WeightedRuleSetProfileRequiredLabelRule:
    message: str

    def check(self, item: WeightedRuleSetProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRuleSetProfilePinnedGuardRule:
    limit: int

    def check(self, item: WeightedRuleSetProfile) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class WeightedRuleSetProfileRequiredTitleRule:
    message: str

    def check(self, item: WeightedRuleSetProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRuleSetProfileValidator:
    """Runs every rule of a weighted rule set profile."""

    rules: list[WeightedRuleSetProfileRule]

    def validate(self, item: WeightedRuleSetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedRuleSetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRuleSetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rule_set_profile_validator() -> WeightedRuleSetProfileValidator:
    return WeightedRuleSetProfileValidator(
        rules=[WeightedRuleSetProfileRequiredLabelRule(message="weighted rule set profile needs an entry"), WeightedRuleSetProfilePinnedGuardRule(limit=16), WeightedRuleSetProfileRequiredTitleRule(message="weighted rule set profile needs a value")],
    )


class WeightedRuleSetProfileFactor(Protocol):
    """One step of the weighted rule set profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRuleSetProfile, value: float) -> float: ...


@dataclass
class PercentWeightedRuleSetProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedRuleSetProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelWeightedRuleSetProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedRuleSetProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedRuleSetProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedRuleSetProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedRuleSetProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedRuleSetProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedRuleSetProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedRuleSetProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedRuleSetProfileEngine:
    """Runs the weighted rule set profile steps in order and keeps a trace of each."""

    steps: list[WeightedRuleSetProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedRuleSetProfile) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedRuleSetProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_rule_set_profile_engine(flags: Registry) -> WeightedRuleSetProfileEngine:
    return WeightedRuleSetProfileEngine(
        steps=[PercentWeightedRuleSetProfileAdjuster(percent=22.0), LabelWeightedRuleSetProfileAdjuster(factors={"east": 1.13, "south": 1.36, "online": 0.78}), TieredWeightedRuleSetProfileAdjuster(bounds=[5059.0, 5412.0, 6244.0], rates=[1.13, 0.93, 0.97]), FlaggedWeightedRuleSetProfileAdjuster(flags=flags, flag="weighted-rule-set-profile-pending", percent=2.7), CapWeightedRuleSetProfileAdjuster(cap=30839.0)],
        trace=[],
        floor=3.7,
        ceiling=47378.8,
    )


@dataclass
class WeightedRuleSetProfileReport:
    """Totals of weighted rule set profiles by label."""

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


def build_weighted_rule_set_profile_report(
    title: str,
    items: list[WeightedRuleSetProfile],
    clock: Clock,
) -> WeightedRuleSetProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedRuleSetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_rule_set_profile(score: float) -> str:
    """Names the band a weighted rule set profile score falls in."""
    if score < 15.2:
        return "elevated"
    if score < 15.6:
        return "ok"
    if score < 21.5:
        return "critical"
    if score < 72.1:
        return "minimal"
    return "low"


def weighted_rule_set_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_weighted_rule_set_profile_code(code: str) -> str:
    """Puts a weighted rule set profile code in its canonical WRSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WRSP-"):
        return clean
    return f"WRSP-{clean.replace(' ', '-')}"


def weighted_rule_set_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
