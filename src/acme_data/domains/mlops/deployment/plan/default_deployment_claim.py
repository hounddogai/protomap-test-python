"""Default deployment claims: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultDeploymentClaimStatus(StrEnum):
    """Where a default deployment claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultDeploymentClaim:
    """A default deployment claim. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    updated_at: int
    drift: float
    ends_at: int
    rate: float
    bytes_scanned: int
    contact_email: str
    owner_team: str
    status: DefaultDeploymentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeploymentClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeploymentClaimStatus) -> bool:
        match self.status:
            case DefaultDeploymentClaimStatus.CREATED:
                match next_:
                    case DefaultDeploymentClaimStatus.RETIRED:
                        return True
                return False
            case DefaultDeploymentClaimStatus.VALIDATED:
                return next_ == DefaultDeploymentClaimStatus.PUBLISHED or next_ == DefaultDeploymentClaimStatus.RETIRED
            case DefaultDeploymentClaimStatus.PUBLISHED:
                match next_:
                    case DefaultDeploymentClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDeploymentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default deployment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) + float(self.bytes_scanned), 2)

    def copy(self) -> DefaultDeploymentClaim:
        return DefaultDeploymentClaim(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            drift=self.drift,
            ends_at=self.ends_at,
            rate=self.rate,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_deployment_claim(code: str, title: str) -> DefaultDeploymentClaim:
    """Starts a default deployment claim in status created."""
    return DefaultDeploymentClaim(
        code=code,
        title=title,
        owner_id="",
        updated_at=0,
        drift=0.0,
        ends_at=0,
        rate=0.0,
        bytes_scanned=0,
        contact_email="",
        owner_team="",
        status=DefaultDeploymentClaimStatus.CREATED,
    )


class DefaultDeploymentClaimRule(Protocol):
    """A rule a default deployment claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeploymentClaim) -> list[str]: ...


@dataclass
class DefaultDeploymentClaimRequiredTitleRule:
    message: str

    def check(self, item: DefaultDeploymentClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeploymentClaimAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DefaultDeploymentClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class DefaultDeploymentClaimRequiredOwnerIdRule:
    message: str

    def check(self, item: DefaultDeploymentClaim) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeploymentClaimRequiredCodeRule:
    message: str

    def check(self, item: DefaultDeploymentClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeploymentClaimEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultDeploymentClaim) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDeploymentClaimCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentClaimValidator:
    """Runs every rule of a default deployment claim."""

    rules: list[DefaultDeploymentClaimRule]

    def validate(self, item: DefaultDeploymentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDeploymentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeploymentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_deployment_claim_validator() -> DefaultDeploymentClaimValidator:
    return DefaultDeploymentClaimValidator(
        rules=[DefaultDeploymentClaimRequiredTitleRule(message="default deployment claim needs this field"), DefaultDeploymentClaimAllowedTitleRule(allowed=["weighted", "lenient", "capped"]), DefaultDeploymentClaimRequiredOwnerIdRule(message="default deployment claim needs this field"), DefaultDeploymentClaimRequiredCodeRule(message="default deployment claim needs a value"), DefaultDeploymentClaimEndsAtRangeRule(min=32, max=3600), DefaultDeploymentClaimCodeLengthRule(max_length=80)],
    )


class DefaultDeploymentClaimModifier(Protocol):
    """One step of the default deployment claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDeploymentClaim, value: float) -> float: ...


@dataclass
class MinimumDefaultDeploymentClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDeploymentClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultDeploymentClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDeploymentClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultDeploymentClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDeploymentClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultDeploymentClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultDeploymentClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultDeploymentClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDeploymentClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultDeploymentClaimEngine:
    """Runs the default deployment claim steps in order and keeps a trace of each."""

    steps: list[DefaultDeploymentClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultDeploymentClaim) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[DefaultDeploymentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_deployment_claim_engine(flags: Registry) -> DefaultDeploymentClaimEngine:
    return DefaultDeploymentClaimEngine(
        steps=[MinimumDefaultDeploymentClaimAdjuster(minimum=6.8), PercentDefaultDeploymentClaimAdjuster(percent=-1.7), RoundingDefaultDeploymentClaimAdjuster(step=0.1), FlaggedDefaultDeploymentClaimAdjuster(flags=flags, flag="default-deployment-claim-manual", percent=-9.7), CapDefaultDeploymentClaimAdjuster(cap=20274.0)],
        trace=[],
        floor=2.5,
        ceiling=64149.0,
    )


def classify_default_deployment_claim(score: float) -> str:
    """Names the band a default deployment claim score falls in."""
    if score < 10.6:
        return "low"
    if score < 66.6:
        return "critical"
    return "elevated"


def default_deployment_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_default_deployment_claim_code(code: str) -> str:
    """Puts a default deployment claim code in its canonical DDC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DDC-"):
        return clean
    return f"DDC-{clean.replace(' ', '-')}"
