"""Fallback shadow windows: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.audit.primary_shadow_adjustment import PrimaryShadowAdjustment
from acme_data.domains.mlops.shadow.audit.shadow_summary import classify_shadow_summary
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackShadowWindowStatus(StrEnum):
    """Where a fallback shadow window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackShadowWindow:
    """A fallback shadow window as the shadow team keeps it."""

    code: str
    title: str
    owner_team: str
    accuracy: float
    cost: float
    region: str
    visible: bool
    version: int
    dataset_id: str
    status: FallbackShadowWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackShadowWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackShadowWindowStatus) -> bool:
        match self.status:
            case FallbackShadowWindowStatus.OPEN:
                return next_ == FallbackShadowWindowStatus.REOPENED
            case FallbackShadowWindowStatus.IN_REVIEW:
                match next_:
                    case FallbackShadowWindowStatus.REOPENED:
                        return True
                return False
            case FallbackShadowWindowStatus.RESOLVED:
                return next_ == FallbackShadowWindowStatus.REOPENED or next_ == FallbackShadowWindowStatus.ARCHIVED
            case FallbackShadowWindowStatus.REOPENED:
                match next_:
                    case FallbackShadowWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackShadowWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback shadow window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'fallback shadow window'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.cost * self.accuracy, 2)

    def copy(self) -> FallbackShadowWindow:
        return FallbackShadowWindow(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            cost=self.cost,
            region=self.region,
            visible=self.visible,
            version=self.version,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_shadow_window(code: str, title: str) -> FallbackShadowWindow:
    """Starts a fallback shadow window in status open."""
    return FallbackShadowWindow(
        code=code,
        title=title,
        owner_team="",
        accuracy=0.0,
        cost=0.0,
        region="",
        visible=False,
        version=0,
        dataset_id="",
        status=FallbackShadowWindowStatus.OPEN,
    )


class FallbackShadowWindowRule(Protocol):
    """A rule a fallback shadow window must pass. Check returns its problems, or none."""

    def check(self, item: FallbackShadowWindow) -> list[str]: ...


@dataclass
class FallbackShadowWindowRequiredOwnerTeamRule:
    message: str

    def check(self, item: FallbackShadowWindow) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackShadowWindowCodeLengthRule:
    max_length: int

    def check(self, item: FallbackShadowWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackShadowWindowAllowedRegionRule:
    allowed: list[str]

    def check(self, item: FallbackShadowWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is too long"]
        return []


@dataclass
class FallbackShadowWindowAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: FallbackShadowWindow) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class FallbackShadowWindowValidator:
    """Runs every rule of a fallback shadow window."""

    rules: list[FallbackShadowWindowRule]

    def validate(self, item: FallbackShadowWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackShadowWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackShadowWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_shadow_window_validator() -> FallbackShadowWindowValidator:
    return FallbackShadowWindowValidator(
        rules=[FallbackShadowWindowRequiredOwnerTeamRule(message="fallback shadow window needs this field"), FallbackShadowWindowCodeLengthRule(max_length=16), FallbackShadowWindowAllowedRegionRule(allowed=[]), FallbackShadowWindowAccuracyRangeRule(min=0.7, max=1649.2)],
    )


def probe_fallback_shadow_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-shadow-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_shadow_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28733.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28733.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_shadow_window(score: float) -> str:
    """Names the band a fallback shadow window score falls in."""
    if score < 62.9:
        return "medium"
    if score < 76.8:
        return "elevated"
    return "low"


def summarize_primary_shadow_adjustments_for_window(items: list[PrimaryShadowAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_shadow_windows_from_adjustment(
    items: list[PrimaryShadowAdjustment],
) -> list[FallbackShadowWindow]:
    out: list[FallbackShadowWindow] = []
    for item in items:
        derived = new_fallback_shadow_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_fallback_shadow_window(item: FallbackShadowWindow) -> str:
    return classify_shadow_summary(item.weighted_total())
