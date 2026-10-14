"""Rollback metrics: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.notice.seasonal_deployment_claim import seasonal_deployment_claim_bucket
from acme_data.domains.mlops.deployment.notice.weighted_deployment_notice import WeightedDeploymentNotice
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollbackMetricStatus(StrEnum):
    """Where a rollback metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackMetric:
    """The record of a rollback metric and its current status."""

    code: str
    label: str
    description: str
    revision: int
    approved: bool
    checksum: str
    title: str
    drift: float
    active: bool
    unit: str
    status: RollbackMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackMetricStatus) -> bool:
        match self.status:
            case RollbackMetricStatus.PROPOSED:
                match next_:
                    case RollbackMetricStatus.WITHDRAWN:
                        return True
                return False
            case RollbackMetricStatus.APPROVED:
                match next_:
                    case RollbackMetricStatus.WITHDRAWN:
                        return True
                return False
            case RollbackMetricStatus.REJECTED:
                match next_:
                    case RollbackMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.drift - float(self.revision), 2)

    def copy(self) -> RollbackMetric:
        return RollbackMetric(
            code=self.code,
            label=self.label,
            description=self.description,
            revision=self.revision,
            approved=self.approved,
            checksum=self.checksum,
            title=self.title,
            drift=self.drift,
            active=self.active,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rollback_metric(code: str, label: str) -> RollbackMetric:
    """Starts a rollback metric in status proposed."""
    return RollbackMetric(
        code=code,
        label=label,
        description="",
        revision=0,
        approved=False,
        checksum="",
        title="",
        drift=0.0,
        active=False,
        unit="",
        status=RollbackMetricStatus.PROPOSED,
    )


class RollbackMetricRule(Protocol):
    """A rule a rollback metric must pass. Check returns its problems, or none."""

    def check(self, item: RollbackMetric) -> list[str]: ...


@dataclass
class RollbackMetricDescriptionLengthRule:
    max_length: int

    def check(self, item: RollbackMetric) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackMetricRequiredDescriptionRule:
    message: str

    def check(self, item: RollbackMetric) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackMetricCodeLengthRule:
    max_length: int

    def check(self, item: RollbackMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackMetricApprovedGuardRule:
    limit: int

    def check(self, item: RollbackMetric) -> list[str]:
        if item.approved and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while approved"]
        return []


@dataclass
class RollbackMetricCodePrefixRule:
    prefix: str

    def check(self, item: RollbackMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackMetricLabelLengthRule:
    max_length: int

    def check(self, item: RollbackMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackMetricValidator:
    """Runs every rule of a rollback metric."""

    rules: list[RollbackMetricRule]

    def validate(self, item: RollbackMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_metric_validator() -> RollbackMetricValidator:
    return RollbackMetricValidator(
        rules=[RollbackMetricDescriptionLengthRule(max_length=80), RollbackMetricRequiredDescriptionRule(message="rollback metric needs this field"), RollbackMetricCodeLengthRule(max_length=86400), RollbackMetricApprovedGuardRule(limit=64), RollbackMetricCodePrefixRule(prefix="ACM"), RollbackMetricLabelLengthRule(max_length=32)],
    )


class RollbackMetricAdjuster(Protocol):
    """One step of the rollback metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackMetric, value: float) -> float: ...


@dataclass
class UnitRollbackMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RollbackMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollbackMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollbackMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollbackMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackMetricEngine:
    """Runs the rollback metric steps in order and keeps a trace of each."""

    steps: list[RollbackMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackMetric) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_metric_engine(flags: Registry) -> RollbackMetricEngine:
    return RollbackMetricEngine(
        steps=[UnitRollbackMetricAdjuster(factors={"south": 1.38, "east": 1.08, "retail": 0.78}), FlaggedRollbackMetricAdjuster(flags=flags, flag="rollback-metric-lenient", percent=-1.1), MinimumRollbackMetricAdjuster(minimum=2.0), TieredRollbackMetricAdjuster(bounds=[4732.0, 8466.0], rates=[0.97, 0.8])],
        trace=[],
        floor=2.9,
        ceiling=74383.4,
    )


@dataclass
class RollbackMetricView:
    """How screens and exports show a rollback metric."""

    code_text: str
    label: str
    description: str
    revision_text: str
    approved: str
    checksum: str
    title: str
    drift: str
    active: str
    unit: str
    status_label: str


def to_rollback_metric_view(item: RollbackMetric) -> RollbackMetricView:
    return RollbackMetricView(
        code_text=item.code,
        label=truncate(item.label, 40),
        description=item.description,
        revision_text=str(item.revision),
        approved=f"{item.approved}",
        checksum=item.checksum,
        title=truncate(item.title, 120),
        drift=format(item.drift, ".2f"),
        active=f"{item.active}",
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_metric_views(items: list[RollbackMetric]) -> list[RollbackMetricView]:
    views: list[RollbackMetricView] = []
    for item in items:
        views.append(to_rollback_metric_view(item))
    return views


def sum_rollback_metric_view(view: RollbackMetricView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_drift = float(view.drift)
    return float(parsed_revision) + parsed_drift


def probe_rollback_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rollback_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78808.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78808.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rollback_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rollback_metric_code(code: str) -> str:
    """Puts a rollback metric code in its canonical RM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RM-"):
        return clean
    return f"RM-{clean.replace(' ', '-')}"


def summarize_weighted_deployment_notices_for_metric(items: list[WeightedDeploymentNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_rollback_metrics_from_notice(items: list[WeightedDeploymentNotice]) -> list[RollbackMetric]:
    out: list[RollbackMetric] = []
    for item in items:
        derived = new_rollback_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_rollback_metric(item: RollbackMetric) -> str:
    return seasonal_deployment_claim_bucket(item.weighted_volume())
