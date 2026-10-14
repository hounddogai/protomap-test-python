"""Deployment manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentManifestStatus(StrEnum):
    """Where a deployment manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeploymentManifest:
    """The record of a deployment manifest and its current status."""

    code: str
    label: str
    reviewer: str
    limit: int
    drift: float
    starts_at: int
    capacity: int
    channel: str
    active: bool
    model_id: str
    duration_minutes: int
    status: DeploymentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeploymentManifestStatus) -> bool:
        match self.status:
            case DeploymentManifestStatus.PROPOSED:
                match next_:
                    case DeploymentManifestStatus.WITHDRAWN:
                        return True
                return False
            case DeploymentManifestStatus.APPROVED:
                match next_:
                    case DeploymentManifestStatus.REJECTED:
                        return True
                return False
            case DeploymentManifestStatus.REJECTED:
                return next_ == DeploymentManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeploymentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'deployment manifest'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.duration_minutes) + float(self.limit), 2)

    def copy(self) -> DeploymentManifest:
        return DeploymentManifest(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            limit=self.limit,
            drift=self.drift,
            starts_at=self.starts_at,
            capacity=self.capacity,
            channel=self.channel,
            active=self.active,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_deployment_manifest(code: str, label: str) -> DeploymentManifest:
    """Starts a deployment manifest in status proposed."""
    return DeploymentManifest(
        code=code,
        label=label,
        reviewer="",
        limit=0,
        drift=0.0,
        starts_at=0,
        capacity=0,
        channel="",
        active=False,
        model_id="",
        duration_minutes=0,
        status=DeploymentManifestStatus.PROPOSED,
    )


class DeploymentManifestRule(Protocol):
    """A rule a deployment manifest must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentManifest) -> list[str]: ...


@dataclass
class DeploymentManifestRequiredCodeRule:
    message: str

    def check(self, item: DeploymentManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentManifestLabelLengthRule:
    max_length: int

    def check(self, item: DeploymentManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentManifestReviewerLengthRule:
    max_length: int

    def check(self, item: DeploymentManifest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentManifestValidator:
    """Runs every rule of a deployment manifest."""

    rules: list[DeploymentManifestRule]

    def validate(self, item: DeploymentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_manifest_validator() -> DeploymentManifestValidator:
    return DeploymentManifestValidator(
        rules=[DeploymentManifestRequiredCodeRule(message="deployment manifest needs this field"), DeploymentManifestLabelLengthRule(max_length=16), DeploymentManifestReviewerLengthRule(max_length=86400)],
    )


class DeploymentManifestFactor(Protocol):
    """One step of the deployment manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentManifest, value: float) -> float: ...


@dataclass
class CapDeploymentManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentManifestDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: DeploymentManifest, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumDeploymentManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentManifestEngine:
    """Runs the deployment manifest steps in order and keeps a trace of each."""

    steps: list[DeploymentManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentManifest) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_manifest_engine() -> DeploymentManifestEngine:
    return DeploymentManifestEngine(
        steps=[CapDeploymentManifestAdjuster(cap=43553.0), DeploymentManifestDurationMinutesOffsetAdjuster(weight=0.29), MinimumDeploymentManifestAdjuster(minimum=36.2)],
        trace=[],
        floor=2.9,
        ceiling=75730.5,
    )


@dataclass
class DeploymentManifestView:
    """How screens and exports show a deployment manifest."""

    code_text: str
    label_text: str
    reviewer_text: str
    limit: str
    drift_text: str
    starts_at: str
    capacity: str
    channel_text: str
    active: str
    model_id_text: str
    duration_minutes: str
    status_label: str


def to_deployment_manifest_view(item: DeploymentManifest) -> DeploymentManifestView:
    return DeploymentManifestView(
        code_text=item.code,
        label_text=item.label,
        reviewer_text=truncate(item.reviewer, 80),
        limit=str(item.limit),
        drift_text=format(item.drift, ".2f"),
        starts_at=str(item.starts_at),
        capacity=str(item.capacity),
        channel_text=item.channel,
        active=f"{item.active}",
        model_id_text=truncate(item.model_id, 120),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_manifest_views(items: list[DeploymentManifest]) -> list[DeploymentManifestView]:
    views: list[DeploymentManifestView] = []
    for item in items:
        views.append(to_deployment_manifest_view(item))
    return views


def sum_deployment_manifest_view(view: DeploymentManifestView) -> float:
    parsed_limit = int(view.limit)
    parsed_drift = float(view.drift_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_limit) + parsed_drift + float(parsed_starts_at)


@dataclass
class DeploymentManifestReport:
    """Totals of deployment manifests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_deployment_manifest_report(
    title: str,
    items: list[DeploymentManifest],
    clock: Clock,
) -> DeploymentManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_deployment_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92296.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92296.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_deployment_manifest(score: float) -> str:
    """Names the band a deployment manifest score falls in."""
    if score < 19.6:
        return "low"
    if score < 29.5:
        return "medium"
    if score < 97.1:
        return "high"
    return "elevated"
