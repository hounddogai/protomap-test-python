"""Scheduled deployment claims: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.policy.default_deployment_policy import DefaultDeploymentPolicy
from acme_data.domains.mlops.deployment.policy.weighted_deployment_group import weighted_deployment_group_bucket
from acme_data.domains.mlops.training_run.threshold.capped_training_run_threshold import (
    normalize_capped_training_run_threshold_code,
)
from acme_data.domains.mlops.training_run.threshold.pending_training_run_summary import PendingTrainingRunSummary
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledDeploymentClaimStatus(StrEnum):
    """Where a scheduled deployment claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledDeploymentClaim:
    """A scheduled deployment claim. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    accuracy: float
    archived: bool
    duration_minutes: int
    status: ScheduledDeploymentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentClaimStatus) -> bool:
        match self.status:
            case ScheduledDeploymentClaimStatus.REQUESTED:
                return next_ == ScheduledDeploymentClaimStatus.REVOKED
            case ScheduledDeploymentClaimStatus.GRANTED:
                match next_:
                    case ScheduledDeploymentClaimStatus.REVOKED | ScheduledDeploymentClaimStatus.EXPIRED:
                        return True
                return False
            case ScheduledDeploymentClaimStatus.REVOKED:
                return next_ == ScheduledDeploymentClaimStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledDeploymentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'scheduled deployment claim'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) + self.accuracy, 2)

    def copy(self) -> ScheduledDeploymentClaim:
        return ScheduledDeploymentClaim(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            accuracy=self.accuracy,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_deployment_claim(code: str, name: str) -> ScheduledDeploymentClaim:
    """Starts a scheduled deployment claim in status requested."""
    return ScheduledDeploymentClaim(
        code=code,
        name=name,
        schema_version=0,
        accuracy=0.0,
        archived=False,
        duration_minutes=0,
        status=ScheduledDeploymentClaimStatus.REQUESTED,
    )


class ScheduledDeploymentClaimRule(Protocol):
    """A rule a scheduled deployment claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeploymentClaim) -> list[str]: ...


@dataclass
class ScheduledDeploymentClaimRequiredCodeRule:
    message: str

    def check(self, item: ScheduledDeploymentClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentClaimArchivedGuardRule:
    limit: int

    def check(self, item: ScheduledDeploymentClaim) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledDeploymentClaimCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDeploymentClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDeploymentClaimNameLengthRule:
    max_length: int

    def check(self, item: ScheduledDeploymentClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDeploymentClaimDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDeploymentClaim) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDeploymentClaimValidator:
    """Runs every rule of a scheduled deployment claim."""

    rules: list[ScheduledDeploymentClaimRule]

    def validate(self, item: ScheduledDeploymentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDeploymentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeploymentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_deployment_claim_validator() -> ScheduledDeploymentClaimValidator:
    return ScheduledDeploymentClaimValidator(
        rules=[ScheduledDeploymentClaimRequiredCodeRule(message="scheduled deployment claim needs an entry"), ScheduledDeploymentClaimArchivedGuardRule(limit=86400), ScheduledDeploymentClaimCodePrefixRule(prefix="X"), ScheduledDeploymentClaimNameLengthRule(max_length=16), ScheduledDeploymentClaimDurationMinutesRangeRule(min=1000, max=1000)],
    )


class ScheduledDeploymentClaimModifier(Protocol):
    """One step of the scheduled deployment claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentClaim, value: float) -> float: ...


@dataclass
class RoundingScheduledDeploymentClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDeploymentClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledDeploymentClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDeploymentClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledDeploymentClaimDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduledDeploymentClaim, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class PercentScheduledDeploymentClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDeploymentClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameScheduledDeploymentClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledDeploymentClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledDeploymentClaimEngine:
    """Runs the scheduled deployment claim steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledDeploymentClaim) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ScheduledDeploymentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_deployment_claim_engine(flags: Registry) -> ScheduledDeploymentClaimEngine:
    return ScheduledDeploymentClaimEngine(
        steps=[RoundingScheduledDeploymentClaimAdjuster(step=1.0), FlaggedScheduledDeploymentClaimAdjuster(flags=flags, flag="scheduled-deployment-claim-adaptive", percent=-6.3), ScheduledDeploymentClaimDurationMinutesOffsetAdjuster(weight=1.11), PercentScheduledDeploymentClaimAdjuster(percent=-23.2), NameScheduledDeploymentClaimAdjuster(factors={"west": 0.87, "online": 0.96, "retail": 0.97})],
        trace=[],
        floor=0.7,
        ceiling=16278.3,
    )


@dataclass
class ScheduledDeploymentClaimView:
    """How screens and exports show a scheduled deployment claim."""

    code: str
    name: str
    schema_version: str
    accuracy: str
    archived: str
    duration_minutes: str
    status_label: str


def to_scheduled_deployment_claim_view(item: ScheduledDeploymentClaim) -> ScheduledDeploymentClaimView:
    return ScheduledDeploymentClaimView(
        code=item.code,
        name=truncate(item.name, 40),
        schema_version=str(item.schema_version),
        accuracy=format(item.accuracy, ".2f"),
        archived=f"{item.archived}",
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_deployment_claim_views(
    items: list[ScheduledDeploymentClaim],
) -> list[ScheduledDeploymentClaimView]:
    views: list[ScheduledDeploymentClaimView] = []
    for item in items:
        views.append(to_scheduled_deployment_claim_view(item))
    return views


def sum_scheduled_deployment_claim_view(view: ScheduledDeploymentClaimView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_schema_version) + parsed_accuracy + float(parsed_duration_minutes)


def merge_scheduled_deployment_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_deployment_claim_code(code: str) -> str:
    """Puts a scheduled deployment claim code in its canonical SDC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDC-"):
        return clean
    return f"SDC-{clean.replace(' ', '-')}"


def scheduled_deployment_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73834.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73834.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_training_run_summaries_for_claim(items: list[PendingTrainingRunSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_deployment_claims_from_summary(
    items: list[PendingTrainingRunSummary],
) -> list[ScheduledDeploymentClaim]:
    out: list[ScheduledDeploymentClaim] = []
    for item in items:
        derived = new_scheduled_deployment_claim(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_scheduled_deployment_claim(item: ScheduledDeploymentClaim) -> str:
    return normalize_capped_training_run_threshold_code(item.code)


def summarize_default_deployment_policies_for_claim(items: list[DefaultDeploymentPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_scheduled_deployment_claims_from_policy(
    items: list[DefaultDeploymentPolicy],
) -> list[ScheduledDeploymentClaim]:
    out: list[ScheduledDeploymentClaim] = []
    for item in items:
        derived = new_scheduled_deployment_claim(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_scheduled_deployment_claim(item: ScheduledDeploymentClaim) -> str:
    return weighted_deployment_group_bucket(item.projected_total())
