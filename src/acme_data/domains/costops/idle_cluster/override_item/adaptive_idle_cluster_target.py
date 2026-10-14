"""Adaptive idle cluster targets: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.budget_allocation.budget_draft import BudgetDraft
from acme_data.domains.costops.budget.budget_allocation.fallback_budget_draft import fallback_budget_draft_weight
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveIdleClusterTargetStatus(StrEnum):
    """Where a adaptive idle cluster target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveIdleClusterTarget:
    """A adaptive idle cluster target as the idle cluster team keeps it."""

    code: str
    title: str
    expires_at: int
    minimum: float
    ratio: float
    sample_rate: float
    created_at: int
    contact_email: str
    notes: str
    maximum: float
    duration_minutes: int
    status: AdaptiveIdleClusterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIdleClusterTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIdleClusterTargetStatus) -> bool:
        match self.status:
            case AdaptiveIdleClusterTargetStatus.IDLE:
                match next_:
                    case AdaptiveIdleClusterTargetStatus.WARMING | AdaptiveIdleClusterTargetStatus.READY:
                        return True
                return False
            case AdaptiveIdleClusterTargetStatus.WARMING:
                return next_ == AdaptiveIdleClusterTargetStatus.READY or next_ == AdaptiveIdleClusterTargetStatus.STOPPED
            case AdaptiveIdleClusterTargetStatus.READY:
                match next_:
                    case AdaptiveIdleClusterTargetStatus.DRAINING | AdaptiveIdleClusterTargetStatus.STOPPED:
                        return True
                return False
            case AdaptiveIdleClusterTargetStatus.DRAINING:
                return next_ == AdaptiveIdleClusterTargetStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveIdleClusterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive idle cluster target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive idle cluster target'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.sample_rate - float(self.created_at), 2)

    def copy(self) -> AdaptiveIdleClusterTarget:
        return AdaptiveIdleClusterTarget(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            minimum=self.minimum,
            ratio=self.ratio,
            sample_rate=self.sample_rate,
            created_at=self.created_at,
            contact_email=self.contact_email,
            notes=self.notes,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_idle_cluster_target(code: str, title: str) -> AdaptiveIdleClusterTarget:
    """Starts a adaptive idle cluster target in status idle."""
    return AdaptiveIdleClusterTarget(
        code=code,
        title=title,
        expires_at=0,
        minimum=0.0,
        ratio=0.0,
        sample_rate=0.0,
        created_at=0,
        contact_email="",
        notes="",
        maximum=0.0,
        duration_minutes=0,
        status=AdaptiveIdleClusterTargetStatus.IDLE,
    )


class AdaptiveIdleClusterTargetRule(Protocol):
    """A rule a adaptive idle cluster target must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIdleClusterTarget) -> list[str]: ...


@dataclass
class AdaptiveIdleClusterTargetRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveIdleClusterTarget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveIdleClusterTargetRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveIdleClusterTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIdleClusterTargetSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveIdleClusterTarget) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveIdleClusterTargetExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveIdleClusterTarget) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveIdleClusterTargetCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveIdleClusterTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveIdleClusterTargetValidator:
    """Runs every rule of a adaptive idle cluster target."""

    rules: list[AdaptiveIdleClusterTargetRule]

    def validate(self, item: AdaptiveIdleClusterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveIdleClusterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIdleClusterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_idle_cluster_target_validator() -> AdaptiveIdleClusterTargetValidator:
    return AdaptiveIdleClusterTargetValidator(
        rules=[AdaptiveIdleClusterTargetRatioRangeRule(min=0.9, max=3834.4), AdaptiveIdleClusterTargetRequiredTitleRule(message="adaptive idle cluster target needs an entry"), AdaptiveIdleClusterTargetSampleRateRangeRule(min=8.9, max=4450.2), AdaptiveIdleClusterTargetExpiresAtRangeRule(min=16, max=16), AdaptiveIdleClusterTargetCodePrefixRule(prefix="Q")],
    )


class AdaptiveIdleClusterTargetModifier(Protocol):
    """One step of the adaptive idle cluster target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveIdleClusterTarget, value: float) -> float: ...


@dataclass
class TitleAdaptiveIdleClusterTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveIdleClusterTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveIdleClusterTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveIdleClusterTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveIdleClusterTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveIdleClusterTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveIdleClusterTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveIdleClusterTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveIdleClusterTargetMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: AdaptiveIdleClusterTarget, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class AdaptiveIdleClusterTargetEngine:
    """Runs the adaptive idle cluster target steps in order and keeps a trace of each."""

    steps: list[AdaptiveIdleClusterTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveIdleClusterTarget) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[AdaptiveIdleClusterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_idle_cluster_target_engine(flags: Registry) -> AdaptiveIdleClusterTargetEngine:
    return AdaptiveIdleClusterTargetEngine(
        steps=[TitleAdaptiveIdleClusterTargetAdjuster(factors={"west": 1.08, "online": 0.93}), TieredAdaptiveIdleClusterTargetAdjuster(bounds=[7033.0, 7455.0, 8361.0, 9055.0], rates=[0.98, 0.88, 1.07, 0.99]), FlaggedAdaptiveIdleClusterTargetAdjuster(flags=flags, flag="adaptive-idle-cluster-target-manual", percent=9.0), CapAdaptiveIdleClusterTargetAdjuster(cap=29941.0), AdaptiveIdleClusterTargetMinimumOffsetAdjuster(weight=0.29)],
        trace=[],
        floor=2.2,
        ceiling=26770.6,
    )


@dataclass
class AdaptiveIdleClusterTargetView:
    """How screens and exports show a adaptive idle cluster target."""

    code: str
    title_text: str
    expires_at: str
    minimum_text: str
    ratio: str
    sample_rate: str
    created_at: str
    contact_email: str
    notes: str
    maximum_text: str
    duration_minutes: str
    status_label: str


def to_adaptive_idle_cluster_target_view(item: AdaptiveIdleClusterTarget) -> AdaptiveIdleClusterTargetView:
    return AdaptiveIdleClusterTargetView(
        code=item.code,
        title_text=item.title,
        expires_at=str(item.expires_at),
        minimum_text=format(item.minimum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        created_at=str(item.created_at),
        contact_email=item.contact_email,
        notes=truncate(item.notes, 40),
        maximum_text=format(item.maximum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_idle_cluster_target_views(
    items: list[AdaptiveIdleClusterTarget],
) -> list[AdaptiveIdleClusterTargetView]:
    views: list[AdaptiveIdleClusterTargetView] = []
    for item in items:
        views.append(to_adaptive_idle_cluster_target_view(item))
    return views


def sum_adaptive_idle_cluster_target_view(view: AdaptiveIdleClusterTargetView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_minimum = float(view.minimum_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_expires_at) + parsed_minimum + parsed_ratio


def classify_adaptive_idle_cluster_target(score: float) -> str:
    """Names the band a adaptive idle cluster target score falls in."""
    if score < 15.3:
        return "critical"
    if score < 31.0:
        return "minimal"
    if score < 40.3:
        return "high"
    if score < 81.9:
        return "low"
    return "elevated"


def adaptive_idle_cluster_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53028.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53028.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_idle_cluster_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_adaptive_idle_cluster_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-idle-cluster-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_budget_drafts_for_target(items: list[BudgetDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_idle_cluster_targets_from_draft(items: list[BudgetDraft]) -> list[AdaptiveIdleClusterTarget]:
    out: list[AdaptiveIdleClusterTarget] = []
    for item in items:
        derived = new_adaptive_idle_cluster_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_adaptive_idle_cluster_target(item: AdaptiveIdleClusterTarget) -> float:
    return fallback_budget_draft_weight(5, True)
