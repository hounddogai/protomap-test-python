"""Deployment targets: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.policy.feature_view_schedule import (
    FeatureViewSchedule,
    classify_feature_view_schedule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentTargetStatus(StrEnum):
    """Where a deployment target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeploymentTarget:
    """One deployment target, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    phone: str
    ends_at: int
    contact_email: str
    status: DeploymentTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentTargetStatus) -> bool:
        match self.status:
            case DeploymentTargetStatus.REQUESTED:
                return next_ == DeploymentTargetStatus.GRANTED or next_ == DeploymentTargetStatus.REVOKED
            case DeploymentTargetStatus.GRANTED:
                match next_:
                    case DeploymentTargetStatus.REVOKED | DeploymentTargetStatus.EXPIRED:
                        return True
                return False
            case DeploymentTargetStatus.REVOKED:
                return next_ == DeploymentTargetStatus.EXPIRED
        return False

    def move_to(self, next_: DeploymentTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.discount * float(self.ends_at), 2)

    def copy(self) -> DeploymentTarget:
        return DeploymentTarget(
            code=self.code,
            title=self.title,
            discount=self.discount,
            phone=self.phone,
            ends_at=self.ends_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_target(code: str, title: str) -> DeploymentTarget:
    """Starts a deployment target in status requested."""
    return DeploymentTarget(
        code=code,
        title=title,
        discount=0.0,
        phone="",
        ends_at=0,
        contact_email="",
        status=DeploymentTargetStatus.REQUESTED,
    )


class DeploymentTargetRule(Protocol):
    """A rule a deployment target must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentTarget) -> list[str]: ...


@dataclass
class DeploymentTargetPhoneLengthRule:
    max_length: int

    def check(self, item: DeploymentTarget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentTargetContactEmailLengthRule:
    max_length: int

    def check(self, item: DeploymentTarget) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentTargetRequiredContactEmailRule:
    message: str

    def check(self, item: DeploymentTarget) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentTargetRequiredPhoneRule:
    message: str

    def check(self, item: DeploymentTarget) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentTargetRequiredTitleRule:
    message: str

    def check(self, item: DeploymentTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentTargetValidator:
    """Runs every rule of a deployment target."""

    rules: list[DeploymentTargetRule]

    def validate(self, item: DeploymentTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_target_validator() -> DeploymentTargetValidator:
    return DeploymentTargetValidator(
        rules=[DeploymentTargetPhoneLengthRule(max_length=32), DeploymentTargetContactEmailLengthRule(max_length=255), DeploymentTargetRequiredContactEmailRule(message="deployment target needs an entry"), DeploymentTargetRequiredPhoneRule(message="deployment target needs an entry"), DeploymentTargetRequiredTitleRule(message="deployment target needs an entry")],
    )


class DeploymentTargetStep(Protocol):
    """One step of the deployment target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentTarget, value: float) -> float: ...


@dataclass
class CapDeploymentTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDeploymentTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleDeploymentTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeploymentTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeploymentTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeploymentTargetEngine:
    """Runs the deployment target steps in order and keeps a trace of each."""

    steps: list[DeploymentTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentTarget) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[DeploymentTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_target_engine() -> DeploymentTargetEngine:
    return DeploymentTargetEngine(
        steps=[CapDeploymentTargetAdjuster(cap=34447.0), MinimumDeploymentTargetAdjuster(minimum=38.5), TitleDeploymentTargetAdjuster(factors={"east": 1.19, "central": 1.07, "south": 1.27}), TieredDeploymentTargetAdjuster(bounds=[3715.0, 4582.0, 8256.0, 8408.0], rates=[1.09, 0.81, 0.95, 1.0])],
        trace=[],
        floor=1.0,
        ceiling=23822.3,
    )


@dataclass
class DeploymentTargetView:
    """How screens and exports show a deployment target."""

    code: str
    title: str
    discount: str
    phone: str
    ends_at: str
    contact_email: str
    status_label: str


def to_deployment_target_view(item: DeploymentTarget) -> DeploymentTargetView:
    return DeploymentTargetView(
        code=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        phone=item.phone,
        ends_at=str(item.ends_at),
        contact_email=truncate(item.contact_email, 80),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_target_views(items: list[DeploymentTarget]) -> list[DeploymentTargetView]:
    views: list[DeploymentTargetView] = []
    for item in items:
        views.append(to_deployment_target_view(item))
    return views


def sum_deployment_target_view(view: DeploymentTargetView) -> float:
    parsed_discount = float(view.discount)
    parsed_ends_at = int(view.ends_at)
    return parsed_discount + float(parsed_ends_at)


@dataclass
class DeploymentTargetReport:
    """Totals of deployment targets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_deployment_target_report(
    title: str,
    items: list[DeploymentTarget],
    clock: Clock,
) -> DeploymentTargetReport:
    groups: dict[str, list[DeploymentTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DeploymentTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def deployment_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_deployment_target_code(code: str) -> str:
    """Puts a deployment target code in its canonical DT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DT-"):
        return clean
    return f"DT-{clean.replace(' ', '-')}"


def deployment_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_feature_view_schedules_for_target(items: list[FeatureViewSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_deployment_targets_from_schedule(items: list[FeatureViewSchedule]) -> list[DeploymentTarget]:
    out: list[DeploymentTarget] = []
    for item in items:
        derived = new_deployment_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_deployment_target(item: DeploymentTarget) -> str:
    return classify_feature_view_schedule(item.effective_value())
