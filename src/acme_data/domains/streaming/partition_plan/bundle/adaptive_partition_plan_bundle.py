"""Adaptive partition plan bundles: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptivePartitionPlanBundleStatus(StrEnum):
    """Where a adaptive partition plan bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptivePartitionPlanBundle:
    """The record of a adaptive partition plan bundle and its current status."""

    code: str
    title: str
    window_days: int
    starts_at: int
    rate: float
    maximum: float
    model_id: str
    owner_team: str
    channel: str
    priority: int
    status: AdaptivePartitionPlanBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePartitionPlanBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptivePartitionPlanBundleStatus) -> bool:
        match self.status:
            case AdaptivePartitionPlanBundleStatus.PROPOSED:
                match next_:
                    case AdaptivePartitionPlanBundleStatus.WITHDRAWN:
                        return True
                return False
            case AdaptivePartitionPlanBundleStatus.APPROVED:
                return next_ == AdaptivePartitionPlanBundleStatus.REJECTED or next_ == AdaptivePartitionPlanBundleStatus.WITHDRAWN
            case AdaptivePartitionPlanBundleStatus.REJECTED:
                return next_ == AdaptivePartitionPlanBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptivePartitionPlanBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive partition plan bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive partition plan bundle'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.rate - self.maximum, 2)

    def copy(self) -> AdaptivePartitionPlanBundle:
        return AdaptivePartitionPlanBundle(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            starts_at=self.starts_at,
            rate=self.rate,
            maximum=self.maximum,
            model_id=self.model_id,
            owner_team=self.owner_team,
            channel=self.channel,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_partition_plan_bundle(code: str, title: str) -> AdaptivePartitionPlanBundle:
    """Starts a adaptive partition plan bundle in status proposed."""
    return AdaptivePartitionPlanBundle(
        code=code,
        title=title,
        window_days=0,
        starts_at=0,
        rate=0.0,
        maximum=0.0,
        model_id="",
        owner_team="",
        channel="",
        priority=0,
        status=AdaptivePartitionPlanBundleStatus.PROPOSED,
    )


class AdaptivePartitionPlanBundleRule(Protocol):
    """A rule a adaptive partition plan bundle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePartitionPlanBundle) -> list[str]: ...


@dataclass
class AdaptivePartitionPlanBundleRequiredTitleRule:
    message: str

    def check(self, item: AdaptivePartitionPlanBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePartitionPlanBundleCodeLengthRule:
    max_length: int

    def check(self, item: AdaptivePartitionPlanBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePartitionPlanBundleRequiredOwnerTeamRule:
    message: str

    def check(self, item: AdaptivePartitionPlanBundle) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePartitionPlanBundleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptivePartitionPlanBundle) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class AdaptivePartitionPlanBundleRequiredCodeRule:
    message: str

    def check(self, item: AdaptivePartitionPlanBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePartitionPlanBundleValidator:
    """Runs every rule of a adaptive partition plan bundle."""

    rules: list[AdaptivePartitionPlanBundleRule]

    def validate(self, item: AdaptivePartitionPlanBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptivePartitionPlanBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePartitionPlanBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_partition_plan_bundle_validator() -> AdaptivePartitionPlanBundleValidator:
    return AdaptivePartitionPlanBundleValidator(
        rules=[AdaptivePartitionPlanBundleRequiredTitleRule(message="adaptive partition plan bundle needs a value"), AdaptivePartitionPlanBundleCodeLengthRule(max_length=80), AdaptivePartitionPlanBundleRequiredOwnerTeamRule(message="adaptive partition plan bundle needs an entry"), AdaptivePartitionPlanBundleWindowDaysRangeRule(min=120, max=120), AdaptivePartitionPlanBundleRequiredCodeRule(message="adaptive partition plan bundle needs a value")],
    )


@dataclass
class AdaptivePartitionPlanBundleView:
    """How screens and exports show a adaptive partition plan bundle."""

    code: str
    title: str
    window_days_text: str
    starts_at: str
    rate: str
    maximum: str
    model_id: str
    owner_team: str
    channel: str
    priority_text: str
    status_label: str


def to_adaptive_partition_plan_bundle_view(item: AdaptivePartitionPlanBundle) -> AdaptivePartitionPlanBundleView:
    return AdaptivePartitionPlanBundleView(
        code=truncate(item.code, 64),
        title=item.title,
        window_days_text=str(item.window_days),
        starts_at=str(item.starts_at),
        rate=format(item.rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        model_id=item.model_id,
        owner_team=item.owner_team,
        channel=truncate(item.channel, 64),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_partition_plan_bundle_views(
    items: list[AdaptivePartitionPlanBundle],
) -> list[AdaptivePartitionPlanBundleView]:
    views: list[AdaptivePartitionPlanBundleView] = []
    for item in items:
        views.append(to_adaptive_partition_plan_bundle_view(item))
    return views


def sum_adaptive_partition_plan_bundle_view(view: AdaptivePartitionPlanBundleView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_starts_at = int(view.starts_at)
    parsed_rate = float(view.rate)
    return float(parsed_window_days) + float(parsed_starts_at) + parsed_rate


def adaptive_partition_plan_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_partition_plan_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_partition_plan_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-partition-plan-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_partition_plan_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30899.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30899.0:
            break
        spent += amount
        accepted += 1
    return accepted
