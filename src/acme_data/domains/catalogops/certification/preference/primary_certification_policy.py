"""Primary certification policies: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PrimaryCertificationPolicyStatus(StrEnum):
    """Where a primary certification policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryCertificationPolicy:
    """A primary certification policy. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    notes: str
    drift: float
    status: PrimaryCertificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationPolicyStatus) -> bool:
        match self.status:
            case PrimaryCertificationPolicyStatus.DRAFT:
                match next_:
                    case PrimaryCertificationPolicyStatus.PENDING | PrimaryCertificationPolicyStatus.ACTIVE:
                        return True
                return False
            case PrimaryCertificationPolicyStatus.PENDING:
                return next_ == PrimaryCertificationPolicyStatus.ACTIVE or next_ == PrimaryCertificationPolicyStatus.CLOSED
            case PrimaryCertificationPolicyStatus.ACTIVE:
                match next_:
                    case PrimaryCertificationPolicyStatus.SUSPENDED | PrimaryCertificationPolicyStatus.CLOSED:
                        return True
                return False
            case PrimaryCertificationPolicyStatus.SUSPENDED:
                match next_:
                    case PrimaryCertificationPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCertificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary certification policy'} {self.code}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> PrimaryCertificationPolicy:
        return PrimaryCertificationPolicy(
            code=self.code,
            title=self.title,
            region=self.region,
            notes=self.notes,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_certification_policy(code: str, title: str) -> PrimaryCertificationPolicy:
    """Starts a primary certification policy in status draft."""
    return PrimaryCertificationPolicy(
        code=code,
        title=title,
        region="",
        notes="",
        drift=0.0,
        status=PrimaryCertificationPolicyStatus.DRAFT,
    )


class PrimaryCertificationPolicyRule(Protocol):
    """A rule a primary certification policy must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationPolicy) -> list[str]: ...


@dataclass
class PrimaryCertificationPolicyRequiredNotesRule:
    message: str

    def check(self, item: PrimaryCertificationPolicy) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationPolicyDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCertificationPolicy) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCertificationPolicyCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCertificationPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCertificationPolicyRequiredRegionRule:
    message: str

    def check(self, item: PrimaryCertificationPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationPolicyValidator:
    """Runs every rule of a primary certification policy."""

    rules: list[PrimaryCertificationPolicyRule]

    def validate(self, item: PrimaryCertificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_policy_validator() -> PrimaryCertificationPolicyValidator:
    return PrimaryCertificationPolicyValidator(
        rules=[PrimaryCertificationPolicyRequiredNotesRule(message="primary certification policy needs a value"), PrimaryCertificationPolicyDriftRangeRule(min=3.7, max=852.0), PrimaryCertificationPolicyCodePrefixRule(prefix="X"), PrimaryCertificationPolicyRequiredRegionRule(message="primary certification policy needs this field")],
    )


class PrimaryCertificationPolicyModifier(Protocol):
    """One step of the primary certification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationPolicy, value: float) -> float: ...


@dataclass
class RoundingPrimaryCertificationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCertificationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryCertificationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryCertificationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionPrimaryCertificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PrimaryCertificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimaryCertificationPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCertificationPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCertificationPolicyEngine:
    """Runs the primary certification policy steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryCertificationPolicy) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryCertificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_certification_policy_engine(flags: Registry) -> PrimaryCertificationPolicyEngine:
    return PrimaryCertificationPolicyEngine(
        steps=[RoundingPrimaryCertificationPolicyAdjuster(step=0.05), FlaggedPrimaryCertificationPolicyAdjuster(flags=flags, flag="primary-certification-policy-pending", percent=5.0), RegionPrimaryCertificationPolicyAdjuster(factors={"online": 1.34}), CapPrimaryCertificationPolicyAdjuster(cap=43585.0)],
        trace=[],
        floor=0.7,
        ceiling=10468.6,
    )


def primary_certification_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10767.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_certification_policy(score: float) -> str:
    """Names the band a primary certification policy score falls in."""
    if score < 3.9:
        return "high"
    if score < 22.3:
        return "minimal"
    if score < 97.0:
        return "elevated"
    return "watch"


def primary_certification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def primary_certification_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
