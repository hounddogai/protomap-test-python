"""Masking rule quotas: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_estimate.rolling_access_request_estimate import (
    RollingAccessRequestEstimate,
)
from acme_data.domains.governance.access_request.request_estimate.tiered_access_request_draft import (
    classify_tiered_access_request_draft,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MaskingRuleQuotaStatus(StrEnum):
    """Where a masking rule quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MaskingRuleQuota:
    """One masking rule quota, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    window_days: int
    quantity: int
    phone: str
    archived: bool
    grace_days: int
    weight: float
    timezone: str
    attempts: int
    status: MaskingRuleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleQuotaStatus) -> bool:
        match self.status:
            case MaskingRuleQuotaStatus.PLANNED:
                return next_ == MaskingRuleQuotaStatus.IN_PROGRESS
            case MaskingRuleQuotaStatus.SCHEDULED:
                return next_ == MaskingRuleQuotaStatus.IN_PROGRESS or next_ == MaskingRuleQuotaStatus.CANCELLED
            case MaskingRuleQuotaStatus.IN_PROGRESS:
                match next_:
                    case MaskingRuleQuotaStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleQuotaStatus.COMPLETED:
                return next_ == MaskingRuleQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: MaskingRuleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(float(self.grace_days) + float(self.window_days), 2)

    def copy(self) -> MaskingRuleQuota:
        return MaskingRuleQuota(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            window_days=self.window_days,
            quantity=self.quantity,
            phone=self.phone,
            archived=self.archived,
            grace_days=self.grace_days,
            weight=self.weight,
            timezone=self.timezone,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_masking_rule_quota(code: str, name: str) -> MaskingRuleQuota:
    """Starts a masking rule quota in status planned."""
    return MaskingRuleQuota(
        code=code,
        name=name,
        owner_team="",
        window_days=0,
        quantity=0,
        phone="",
        archived=False,
        grace_days=0,
        weight=0.0,
        timezone="",
        attempts=0,
        status=MaskingRuleQuotaStatus.PLANNED,
    )


class MaskingRuleQuotaRule(Protocol):
    """A rule a masking rule quota must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleQuota) -> list[str]: ...


@dataclass
class MaskingRuleQuotaArchivedGuardRule:
    limit: int

    def check(self, item: MaskingRuleQuota) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class MaskingRuleQuotaNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleQuotaWeightRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleQuota) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleQuotaValidator:
    """Runs every rule of a masking rule quota."""

    rules: list[MaskingRuleQuotaRule]

    def validate(self, item: MaskingRuleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_quota_validator() -> MaskingRuleQuotaValidator:
    return MaskingRuleQuotaValidator(
        rules=[MaskingRuleQuotaArchivedGuardRule(limit=16), MaskingRuleQuotaNameLengthRule(max_length=1000), MaskingRuleQuotaWeightRangeRule(min=7.7, max=2891.0)],
    )


class MaskingRuleQuotaModifier(Protocol):
    """One step of the masking rule quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleQuota, value: float) -> float: ...


@dataclass
class PercentMaskingRuleQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMaskingRuleQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMaskingRuleQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleQuotaEngine:
    """Runs the masking rule quota steps in order and keeps a trace of each."""

    steps: list[MaskingRuleQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MaskingRuleQuota) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_masking_rule_quota_engine(flags: Registry) -> MaskingRuleQuotaEngine:
    return MaskingRuleQuotaEngine(
        steps=[PercentMaskingRuleQuotaAdjuster(percent=10.4), RoundingMaskingRuleQuotaAdjuster(step=0.05), FlaggedMaskingRuleQuotaAdjuster(flags=flags, flag="masking-rule-quota-pending", percent=-4.0)],
        trace=[],
        floor=3.3,
        ceiling=53669.7,
    )


@dataclass
class MaskingRuleQuotaView:
    """How screens and exports show a masking rule quota."""

    code_text: str
    name_text: str
    owner_team_text: str
    window_days_text: str
    quantity: str
    phone_text: str
    archived: str
    grace_days: str
    weight: str
    timezone: str
    attempts: str
    status_label: str


def to_masking_rule_quota_view(item: MaskingRuleQuota) -> MaskingRuleQuotaView:
    return MaskingRuleQuotaView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        owner_team_text=item.owner_team,
        window_days_text=str(item.window_days),
        quantity=str(item.quantity),
        phone_text=item.phone,
        archived=f"{item.archived}",
        grace_days=str(item.grace_days),
        weight=format(item.weight, ".2f"),
        timezone=truncate(item.timezone, 80),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_quota_views(items: list[MaskingRuleQuota]) -> list[MaskingRuleQuotaView]:
    views: list[MaskingRuleQuotaView] = []
    for item in items:
        views.append(to_masking_rule_quota_view(item))
    return views


def sum_masking_rule_quota_view(view: MaskingRuleQuotaView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_window_days) + float(parsed_quantity) + float(parsed_grace_days)


def masking_rule_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_masking_rule_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_access_request_estimates_for_quota(
    items: list[RollingAccessRequestEstimate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_masking_rule_quotas_from_estimate(items: list[RollingAccessRequestEstimate]) -> list[MaskingRuleQuota]:
    out: list[MaskingRuleQuota] = []
    for item in items:
        derived = new_masking_rule_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_masking_rule_quota(item: MaskingRuleQuota) -> str:
    return classify_tiered_access_request_draft(item.projected_total())
