"""Scheduled domain adjustments: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledDomainAdjustmentStatus(StrEnum):
    """Where a scheduled domain adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledDomainAdjustment:
    """A scheduled domain adjustment as the domain team keeps it."""

    code: str
    title: str
    name: str
    owner_team: str
    approved: bool
    budget: float
    grace_days: int
    status: ScheduledDomainAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDomainAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledDomainAdjustmentStatus) -> bool:
        match self.status:
            case ScheduledDomainAdjustmentStatus.PROPOSED:
                match next_:
                    case ScheduledDomainAdjustmentStatus.APPROVED | ScheduledDomainAdjustmentStatus.REJECTED:
                        return True
                return False
            case ScheduledDomainAdjustmentStatus.APPROVED:
                match next_:
                    case ScheduledDomainAdjustmentStatus.REJECTED | ScheduledDomainAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledDomainAdjustmentStatus.REJECTED:
                match next_:
                    case ScheduledDomainAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDomainAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled domain adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(float(self.grace_days) + self.budget, 2)

    def copy(self) -> ScheduledDomainAdjustment:
        return ScheduledDomainAdjustment(
            code=self.code,
            title=self.title,
            name=self.name,
            owner_team=self.owner_team,
            approved=self.approved,
            budget=self.budget,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_domain_adjustment(code: str, title: str) -> ScheduledDomainAdjustment:
    """Starts a scheduled domain adjustment in status proposed."""
    return ScheduledDomainAdjustment(
        code=code,
        title=title,
        name="",
        owner_team="",
        approved=False,
        budget=0.0,
        grace_days=0,
        status=ScheduledDomainAdjustmentStatus.PROPOSED,
    )


class ScheduledDomainAdjustmentStep(Protocol):
    """One step of the scheduled domain adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float: ...


@dataclass
class CapScheduledDomainAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledDomainAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamScheduledDomainAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledDomainAdjustmentGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TieredScheduledDomainAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledDomainAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDomainAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledDomainAdjustmentEngine:
    """Runs the scheduled domain adjustment steps in order and keeps a trace of each."""

    steps: list[ScheduledDomainAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledDomainAdjustment) -> float:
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

    def evaluate_all(self, items: list[ScheduledDomainAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_domain_adjustment_engine(flags: Registry) -> ScheduledDomainAdjustmentEngine:
    return ScheduledDomainAdjustmentEngine(
        steps=[CapScheduledDomainAdjustmentAdjuster(cap=47778.0), FlaggedScheduledDomainAdjustmentAdjuster(flags=flags, flag="scheduled-domain-adjustment-batched", percent=-6.8), OwnerTeamScheduledDomainAdjustmentAdjuster(factors={"south": 1.22, "online": 1.2, "east": 1.06}), ScheduledDomainAdjustmentGraceDaysOffsetAdjuster(weight=0.78), TieredScheduledDomainAdjustmentAdjuster(bounds=[3951.0, 4920.0, 6423.0], rates=[0.98, 1.17, 0.82]), PercentScheduledDomainAdjustmentAdjuster(percent=7.1)],
        trace=[],
        floor=0.4,
        ceiling=5928.5,
    )


@dataclass
class ScheduledDomainAdjustmentView:
    """How screens and exports show a scheduled domain adjustment."""

    code_text: str
    title: str
    name: str
    owner_team_text: str
    approved: str
    budget_text: str
    grace_days_text: str
    status_label: str


def to_scheduled_domain_adjustment_view(item: ScheduledDomainAdjustment) -> ScheduledDomainAdjustmentView:
    return ScheduledDomainAdjustmentView(
        code_text=truncate(item.code, 64),
        title=item.title,
        name=item.name,
        owner_team_text=truncate(item.owner_team, 64),
        approved=f"{item.approved}",
        budget_text=format(item.budget, ".2f"),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_domain_adjustment_views(
    items: list[ScheduledDomainAdjustment],
) -> list[ScheduledDomainAdjustmentView]:
    views: list[ScheduledDomainAdjustmentView] = []
    for item in items:
        views.append(to_scheduled_domain_adjustment_view(item))
    return views


def sum_scheduled_domain_adjustment_view(view: ScheduledDomainAdjustmentView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_budget + float(parsed_grace_days)


def scheduled_domain_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_domain_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_scheduled_domain_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-domain-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
