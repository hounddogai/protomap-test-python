"""Weighted certification policies: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedCertificationPolicyStatus(StrEnum):
    """Where a weighted certification policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedCertificationPolicy:
    """The record of a weighted certification policy and its current status."""

    code: str
    title: str
    created_at: int
    sequence: int
    job_id: str
    phone: str
    priority: int
    accuracy: float
    active: bool
    status: WeightedCertificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCertificationPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedCertificationPolicyStatus) -> bool:
        match self.status:
            case WeightedCertificationPolicyStatus.PROPOSED:
                match next_:
                    case WeightedCertificationPolicyStatus.APPROVED | WeightedCertificationPolicyStatus.REJECTED:
                        return True
                return False
            case WeightedCertificationPolicyStatus.APPROVED:
                match next_:
                    case WeightedCertificationPolicyStatus.REJECTED | WeightedCertificationPolicyStatus.WITHDRAWN:
                        return True
                return False
            case WeightedCertificationPolicyStatus.REJECTED:
                match next_:
                    case WeightedCertificationPolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCertificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted certification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * float(self.priority), 2)

    def copy(self) -> WeightedCertificationPolicy:
        return WeightedCertificationPolicy(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            sequence=self.sequence,
            job_id=self.job_id,
            phone=self.phone,
            priority=self.priority,
            accuracy=self.accuracy,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_certification_policy(code: str, title: str) -> WeightedCertificationPolicy:
    """Starts a weighted certification policy in status proposed."""
    return WeightedCertificationPolicy(
        code=code,
        title=title,
        created_at=0,
        sequence=0,
        job_id="",
        phone="",
        priority=0,
        accuracy=0.0,
        active=False,
        status=WeightedCertificationPolicyStatus.PROPOSED,
    )


class WeightedCertificationPolicyRule(Protocol):
    """A rule a weighted certification policy must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCertificationPolicy) -> list[str]: ...


@dataclass
class WeightedCertificationPolicyTitleLengthRule:
    max_length: int

    def check(self, item: WeightedCertificationPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCertificationPolicyPhoneLengthRule:
    max_length: int

    def check(self, item: WeightedCertificationPolicy) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCertificationPolicyRequiredCodeRule:
    message: str

    def check(self, item: WeightedCertificationPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationPolicyValidator:
    """Runs every rule of a weighted certification policy."""

    rules: list[WeightedCertificationPolicyRule]

    def validate(self, item: WeightedCertificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCertificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCertificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_certification_policy_validator() -> WeightedCertificationPolicyValidator:
    return WeightedCertificationPolicyValidator(
        rules=[WeightedCertificationPolicyTitleLengthRule(max_length=255), WeightedCertificationPolicyPhoneLengthRule(max_length=80), WeightedCertificationPolicyRequiredCodeRule(message="weighted certification policy needs this field")],
    )


class WeightedCertificationPolicyFactor(Protocol):
    """One step of the weighted certification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float: ...


@dataclass
class TieredWeightedCertificationPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleWeightedCertificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedCertificationPolicyPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class CapWeightedCertificationPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedCertificationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedCertificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedCertificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedCertificationPolicyEngine:
    """Runs the weighted certification policy steps in order and keeps a trace of each."""

    steps: list[WeightedCertificationPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedCertificationPolicy) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[WeightedCertificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_certification_policy_engine(flags: Registry) -> WeightedCertificationPolicyEngine:
    return WeightedCertificationPolicyEngine(
        steps=[TieredWeightedCertificationPolicyAdjuster(bounds=[248.0, 4746.0, 7360.0, 9490.0], rates=[1.15, 1.11, 1.04, 0.87]), TitleWeightedCertificationPolicyAdjuster(factors={"south": 0.86}), WeightedCertificationPolicyPriorityOffsetAdjuster(weight=1.43), CapWeightedCertificationPolicyAdjuster(cap=5000.0), FlaggedWeightedCertificationPolicyAdjuster(flags=flags, flag="weighted-certification-policy-scheduled", percent=6.9), MinimumWeightedCertificationPolicyAdjuster(minimum=15.9)],
        trace=[],
        floor=4.0,
        ceiling=84084.9,
    )


@dataclass
class WeightedCertificationPolicyView:
    """How screens and exports show a weighted certification policy."""

    code_text: str
    title: str
    created_at: str
    sequence: str
    job_id_text: str
    phone: str
    priority_text: str
    accuracy: str
    active: str
    status_label: str


def to_weighted_certification_policy_view(item: WeightedCertificationPolicy) -> WeightedCertificationPolicyView:
    return WeightedCertificationPolicyView(
        code_text=truncate(item.code, 80),
        title=truncate(item.title, 40),
        created_at=str(item.created_at),
        sequence=str(item.sequence),
        job_id_text=truncate(item.job_id, 80),
        phone=truncate(item.phone, 80),
        priority_text=str(item.priority),
        accuracy=format(item.accuracy, ".2f"),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_certification_policy_views(
    items: list[WeightedCertificationPolicy],
) -> list[WeightedCertificationPolicyView]:
    views: list[WeightedCertificationPolicyView] = []
    for item in items:
        views.append(to_weighted_certification_policy_view(item))
    return views


def sum_weighted_certification_policy_view(view: WeightedCertificationPolicyView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_sequence = int(view.sequence)
    parsed_priority = int(view.priority_text)
    return float(parsed_created_at) + float(parsed_sequence) + float(parsed_priority)


def probe_weighted_certification_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-certification-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_certification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_weighted_certification_policy_code(code: str) -> str:
    """Puts a weighted certification policy code in its canonical WCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCP-"):
        return clean
    return f"WCP-{clean.replace(' ', '-')}"


def weighted_certification_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37495.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37495.0:
            break
        spent += amount
        accepted += 1
    return accepted
