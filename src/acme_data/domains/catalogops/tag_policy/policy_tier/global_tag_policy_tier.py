"""Global tag policy tiers: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.budget.primary_classification_policy import (
    PrimaryClassificationPolicy,
    primary_classification_policy_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalTagPolicyTierStatus(StrEnum):
    """Where a global tag policy tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalTagPolicyTier:
    """One global tag policy tier, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    source: str
    locale: str
    rate: float
    discount: float
    visible: bool
    row_count: int
    unit: str
    tags: list[str]
    status: GlobalTagPolicyTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTagPolicyTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalTagPolicyTierStatus) -> bool:
        match self.status:
            case GlobalTagPolicyTierStatus.REQUESTED:
                match next_:
                    case GlobalTagPolicyTierStatus.GRANTED | GlobalTagPolicyTierStatus.REVOKED:
                        return True
                return False
            case GlobalTagPolicyTierStatus.GRANTED:
                return next_ == GlobalTagPolicyTierStatus.EXPIRED
            case GlobalTagPolicyTierStatus.REVOKED:
                return next_ == GlobalTagPolicyTierStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalTagPolicyTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global tag policy tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.row_count) + self.rate, 2)

    def copy(self) -> GlobalTagPolicyTier:
        return GlobalTagPolicyTier(
            code=self.code,
            label=self.label,
            region=self.region,
            source=self.source,
            locale=self.locale,
            rate=self.rate,
            discount=self.discount,
            visible=self.visible,
            row_count=self.row_count,
            unit=self.unit,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_tag_policy_tier(code: str, label: str) -> GlobalTagPolicyTier:
    """Starts a global tag policy tier in status requested."""
    return GlobalTagPolicyTier(
        code=code,
        label=label,
        region="",
        source="",
        locale="",
        rate=0.0,
        discount=0.0,
        visible=False,
        row_count=0,
        unit="",
        tags=[],
        status=GlobalTagPolicyTierStatus.REQUESTED,
    )


class GlobalTagPolicyTierRule(Protocol):
    """A rule a global tag policy tier must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTagPolicyTier) -> list[str]: ...


@dataclass
class GlobalTagPolicyTierRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalTagPolicyTier) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class GlobalTagPolicyTierCodeLengthRule:
    max_length: int

    def check(self, item: GlobalTagPolicyTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTagPolicyTierTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalTagPolicyTier) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalTagPolicyTierValidator:
    """Runs every rule of a global tag policy tier."""

    rules: list[GlobalTagPolicyTierRule]

    def validate(self, item: GlobalTagPolicyTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTagPolicyTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTagPolicyTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_tag_policy_tier_validator() -> GlobalTagPolicyTierValidator:
    return GlobalTagPolicyTierValidator(
        rules=[GlobalTagPolicyTierRowCountRangeRule(min=32, max=120), GlobalTagPolicyTierCodeLengthRule(max_length=3600), GlobalTagPolicyTierTagsLimitRule(max_count=255, banned=["adaptive"])],
    )


class GlobalTagPolicyTierModifier(Protocol):
    """One step of the global tag policy tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTagPolicyTier, value: float) -> float: ...


@dataclass
class RoundingGlobalTagPolicyTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalTagPolicyTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalTagPolicyTierDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: GlobalTagPolicyTier, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapGlobalTagPolicyTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalTagPolicyTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalTagPolicyTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalTagPolicyTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalTagPolicyTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalTagPolicyTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalTagPolicyTierEngine:
    """Runs the global tag policy tier steps in order and keeps a trace of each."""

    steps: list[GlobalTagPolicyTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalTagPolicyTier) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[GlobalTagPolicyTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_tag_policy_tier_engine(flags: Registry) -> GlobalTagPolicyTierEngine:
    return GlobalTagPolicyTierEngine(
        steps=[RoundingGlobalTagPolicyTierAdjuster(step=0.25), GlobalTagPolicyTierDiscountOffsetAdjuster(weight=0.97), CapGlobalTagPolicyTierAdjuster(cap=41210.0), MinimumGlobalTagPolicyTierAdjuster(minimum=6.3), FlaggedGlobalTagPolicyTierAdjuster(flags=flags, flag="global-tag-policy-tier-weighted", percent=6.9)],
        trace=[],
        floor=4.3,
        ceiling=98329.8,
    )


@dataclass
class GlobalTagPolicyTierReport:
    """Totals of global tag policy tiers by region."""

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


def build_global_tag_policy_tier_report(
    title: str,
    items: list[GlobalTagPolicyTier],
    clock: Clock,
) -> GlobalTagPolicyTierReport:
    groups: dict[str, list[GlobalTagPolicyTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalTagPolicyTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GlobalTagPolicyTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_tag_policy_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def global_tag_policy_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_classification_policies_for_tier(
    items: list[PrimaryClassificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_global_tag_policy_tiers_from_policy(
    items: list[PrimaryClassificationPolicy],
) -> list[GlobalTagPolicyTier]:
    out: list[GlobalTagPolicyTier] = []
    for item in items:
        derived = new_global_tag_policy_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_global_tag_policy_tier(item: GlobalTagPolicyTier) -> float:
    return primary_classification_policy_weight(3, True)
