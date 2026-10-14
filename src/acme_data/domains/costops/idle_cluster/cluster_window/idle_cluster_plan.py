"""Idle cluster plans: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.bundle.idle_cluster_bundle import normalize_idle_cluster_bundle_code
from acme_data.domains.costops.idle_cluster.bundle.idle_cluster_schedule import IdleClusterSchedule
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class IdleClusterPlanStatus(StrEnum):
    """Where a idle cluster plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterPlan:
    """One idle cluster plan, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    grace_days: int
    created_at: int
    margin: float
    quantity: int
    updated_at: int
    checksum: str
    capacity: int
    locale: str
    status: IdleClusterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterPlanStatus) -> bool:
        match self.status:
            case IdleClusterPlanStatus.NEW:
                return next_ == IdleClusterPlanStatus.DONE or next_ == IdleClusterPlanStatus.FAILED
            case IdleClusterPlanStatus.QUEUED:
                match next_:
                    case IdleClusterPlanStatus.RUNNING | IdleClusterPlanStatus.DONE:
                        return True
                return False
            case IdleClusterPlanStatus.RUNNING:
                return next_ == IdleClusterPlanStatus.FAILED
            case IdleClusterPlanStatus.DONE:
                return next_ == IdleClusterPlanStatus.FAILED
        return False

    def move_to(self, next_: IdleClusterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.capacity) - float(self.quantity), 2)

    def copy(self) -> IdleClusterPlan:
        return IdleClusterPlan(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            grace_days=self.grace_days,
            created_at=self.created_at,
            margin=self.margin,
            quantity=self.quantity,
            updated_at=self.updated_at,
            checksum=self.checksum,
            capacity=self.capacity,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_idle_cluster_plan(code: str, label: str) -> IdleClusterPlan:
    """Starts a idle cluster plan in status new."""
    return IdleClusterPlan(
        code=code,
        label=label,
        attributes={},
        grace_days=0,
        created_at=0,
        margin=0.0,
        quantity=0,
        updated_at=0,
        checksum="",
        capacity=0,
        locale="",
        status=IdleClusterPlanStatus.NEW,
    )


class IdleClusterPlanRule(Protocol):
    """A rule a idle cluster plan must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterPlan) -> list[str]: ...


@dataclass
class IdleClusterPlanRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterPlanCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterPlanChecksumLengthRule:
    max_length: int

    def check(self, item: IdleClusterPlan) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterPlanQuantityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterPlan) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterPlanAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: IdleClusterPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class IdleClusterPlanValidator:
    """Runs every rule of a idle cluster plan."""

    rules: list[IdleClusterPlanRule]

    def validate(self, item: IdleClusterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_plan_validator() -> IdleClusterPlanValidator:
    return IdleClusterPlanValidator(
        rules=[IdleClusterPlanRequiredLabelRule(message="idle cluster plan needs this field"), IdleClusterPlanCodePrefixRule(prefix="X"), IdleClusterPlanGraceDaysRangeRule(min=16, max=1000), IdleClusterPlanChecksumLengthRule(max_length=16), IdleClusterPlanQuantityRangeRule(min=32, max=255), IdleClusterPlanAllowedChecksumRule(allowed=["rolling"])],
    )


@dataclass
class IdleClusterPlanView:
    """How screens and exports show a idle cluster plan."""

    code_text: str
    label: str
    grace_days_text: str
    created_at: str
    margin: str
    quantity_text: str
    updated_at: str
    checksum: str
    capacity_text: str
    locale: str
    status_label: str


def to_idle_cluster_plan_view(item: IdleClusterPlan) -> IdleClusterPlanView:
    return IdleClusterPlanView(
        code_text=item.code,
        label=item.label,
        grace_days_text=str(item.grace_days),
        created_at=str(item.created_at),
        margin=format(item.margin, ".2f"),
        quantity_text=str(item.quantity),
        updated_at=str(item.updated_at),
        checksum=truncate(item.checksum, 80),
        capacity_text=str(item.capacity),
        locale=truncate(item.locale, 64),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_plan_views(items: list[IdleClusterPlan]) -> list[IdleClusterPlanView]:
    views: list[IdleClusterPlanView] = []
    for item in items:
        views.append(to_idle_cluster_plan_view(item))
    return views


def sum_idle_cluster_plan_view(view: IdleClusterPlanView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_created_at = int(view.created_at)
    parsed_margin = float(view.margin)
    return float(parsed_grace_days) + float(parsed_created_at) + parsed_margin


def normalize_idle_cluster_plan_code(code: str) -> str:
    """Puts a idle cluster plan code in its canonical ICP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICP-"):
        return clean
    return f"ICP-{clean.replace(' ', '-')}"


def idle_cluster_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def idle_cluster_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_idle_cluster_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_schedules_for_plan(items: list[IdleClusterSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_idle_cluster_plans_from_schedule(items: list[IdleClusterSchedule]) -> list[IdleClusterPlan]:
    out: list[IdleClusterPlan] = []
    for item in items:
        derived = new_idle_cluster_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_idle_cluster_plan(item: IdleClusterPlan) -> str:
    return normalize_idle_cluster_bundle_code(item.code)
