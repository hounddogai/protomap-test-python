"""Deployment requests: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_group.deployment_assignment import (
    DeploymentAssignment,
    deployment_assignment_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeploymentRequestStatus(StrEnum):
    """Where a deployment request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeploymentRequest:
    """The record of a deployment request and its current status."""

    code: str
    name: str
    label: str
    notes: str
    contact_email: str
    partition: str
    grace_days: int
    reviewer: str
    model_id: str
    quantity: int
    status: DeploymentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeploymentRequestStatus) -> bool:
        match self.status:
            case DeploymentRequestStatus.IDLE:
                return next_ == DeploymentRequestStatus.WARMING or next_ == DeploymentRequestStatus.DRAINING
            case DeploymentRequestStatus.WARMING:
                match next_:
                    case DeploymentRequestStatus.DRAINING | DeploymentRequestStatus.STOPPED:
                        return True
                return False
            case DeploymentRequestStatus.READY:
                match next_:
                    case DeploymentRequestStatus.DRAINING | DeploymentRequestStatus.STOPPED:
                        return True
                return False
            case DeploymentRequestStatus.DRAINING:
                match next_:
                    case DeploymentRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'deployment request'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * float(self.grace_days), 2)

    def copy(self) -> DeploymentRequest:
        return DeploymentRequest(
            code=self.code,
            name=self.name,
            label=self.label,
            notes=self.notes,
            contact_email=self.contact_email,
            partition=self.partition,
            grace_days=self.grace_days,
            reviewer=self.reviewer,
            model_id=self.model_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_request(code: str, name: str) -> DeploymentRequest:
    """Starts a deployment request in status idle."""
    return DeploymentRequest(
        code=code,
        name=name,
        label="",
        notes="",
        contact_email="",
        partition="",
        grace_days=0,
        reviewer="",
        model_id="",
        quantity=0,
        status=DeploymentRequestStatus.IDLE,
    )


class DeploymentRequestRule(Protocol):
    """A rule a deployment request must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentRequest) -> list[str]: ...


@dataclass
class DeploymentRequestRequiredLabelRule:
    message: str

    def check(self, item: DeploymentRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeploymentRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DeploymentRequestLabelLengthRule:
    max_length: int

    def check(self, item: DeploymentRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentRequestRequiredNameRule:
    message: str

    def check(self, item: DeploymentRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRequestNameLengthRule:
    max_length: int

    def check(self, item: DeploymentRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentRequestCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentRequestValidator:
    """Runs every rule of a deployment request."""

    rules: list[DeploymentRequestRule]

    def validate(self, item: DeploymentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_request_validator() -> DeploymentRequestValidator:
    return DeploymentRequestValidator(
        rules=[DeploymentRequestRequiredLabelRule(message="deployment request needs a value"), DeploymentRequestAllowedCodeRule(allowed=["batched", "scheduled"]), DeploymentRequestLabelLengthRule(max_length=86400), DeploymentRequestRequiredNameRule(message="deployment request needs this field"), DeploymentRequestNameLengthRule(max_length=3600), DeploymentRequestCodeLengthRule(max_length=255)],
    )


class DeploymentRequestStep(Protocol):
    """One step of the deployment request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentRequest, value: float) -> float: ...


@dataclass
class NameDeploymentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeploymentRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentRequestEngine:
    """Runs the deployment request steps in order and keeps a trace of each."""

    steps: list[DeploymentRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentRequest) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_request_engine() -> DeploymentRequestEngine:
    return DeploymentRequestEngine(
        steps=[NameDeploymentRequestAdjuster(factors={"retail": 0.86}), TieredDeploymentRequestAdjuster(bounds=[946.0, 6938.0, 8197.0], rates=[1.01, 1.18, 1.09]), CapDeploymentRequestAdjuster(cap=8153.0)],
        trace=[],
        floor=0.9,
        ceiling=1490.3,
    )


def normalize_deployment_request_code(code: str) -> str:
    """Puts a deployment request code in its canonical DR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DR-"):
        return clean
    return f"DR-{clean.replace(' ', '-')}"


def merge_deployment_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88427.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88427.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_deployment_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_deployment_assignments_for_request(items: list[DeploymentAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_deployment_requests_from_assignment(items: list[DeploymentAssignment]) -> list[DeploymentRequest]:
    out: list[DeploymentRequest] = []
    for item in items:
        derived = new_deployment_request(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_deployment_request(item: DeploymentRequest) -> str:
    return deployment_assignment_bucket(item.weighted_volume())
