"""Primary profile claims: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryProfileClaimStatus(StrEnum):
    """Where a primary profile claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryProfileClaim:
    """The record of a primary profile claim and its current status."""

    code: str
    label: str
    sample_rate: float
    discount: float
    window_days: int
    source: str
    locale: str
    job_id: str
    phone: str
    attributes: dict[str, str]
    status: PrimaryProfileClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileClaimStatus) -> bool:
        match self.status:
            case PrimaryProfileClaimStatus.IDLE:
                return next_ == PrimaryProfileClaimStatus.WARMING or next_ == PrimaryProfileClaimStatus.READY
            case PrimaryProfileClaimStatus.WARMING:
                match next_:
                    case PrimaryProfileClaimStatus.DRAINING | PrimaryProfileClaimStatus.STOPPED:
                        return True
                return False
            case PrimaryProfileClaimStatus.READY:
                match next_:
                    case PrimaryProfileClaimStatus.DRAINING | PrimaryProfileClaimStatus.STOPPED:
                        return True
                return False
            case PrimaryProfileClaimStatus.DRAINING:
                return next_ == PrimaryProfileClaimStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryProfileClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.sample_rate + self.discount, 2)

    def copy(self) -> PrimaryProfileClaim:
        return PrimaryProfileClaim(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            discount=self.discount,
            window_days=self.window_days,
            source=self.source,
            locale=self.locale,
            job_id=self.job_id,
            phone=self.phone,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_profile_claim(code: str, label: str) -> PrimaryProfileClaim:
    """Starts a primary profile claim in status idle."""
    return PrimaryProfileClaim(
        code=code,
        label=label,
        sample_rate=0.0,
        discount=0.0,
        window_days=0,
        source="",
        locale="",
        job_id="",
        phone="",
        attributes={},
        status=PrimaryProfileClaimStatus.IDLE,
    )


class PrimaryProfileClaimRule(Protocol):
    """A rule a primary profile claim must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileClaim) -> list[str]: ...


@dataclass
class PrimaryProfileClaimRequiredLabelRule:
    message: str

    def check(self, item: PrimaryProfileClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileClaimRequiredSourceRule:
    message: str

    def check(self, item: PrimaryProfileClaim) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileClaimRequiredCodeRule:
    message: str

    def check(self, item: PrimaryProfileClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileClaimLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileClaimSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileClaim) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileClaimValidator:
    """Runs every rule of a primary profile claim."""

    rules: list[PrimaryProfileClaimRule]

    def validate(self, item: PrimaryProfileClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfileClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_claim_validator() -> PrimaryProfileClaimValidator:
    return PrimaryProfileClaimValidator(
        rules=[PrimaryProfileClaimRequiredLabelRule(message="primary profile claim needs an entry"), PrimaryProfileClaimRequiredSourceRule(message="primary profile claim needs an entry"), PrimaryProfileClaimRequiredCodeRule(message="primary profile claim needs a value"), PrimaryProfileClaimLabelLengthRule(max_length=64), PrimaryProfileClaimSourceLengthRule(max_length=255)],
    )


class PrimaryProfileClaimAdjuster(Protocol):
    """One step of the primary profile claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryProfileClaim, value: float) -> float: ...


@dataclass
class PrimaryProfileClaimSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PrimaryProfileClaim, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedPrimaryProfileClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryProfileClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryProfileClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryProfileClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryProfileClaimEngine:
    """Runs the primary profile claim steps in order and keeps a trace of each."""

    steps: list[PrimaryProfileClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryProfileClaim) -> float:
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

    def evaluate_all(self, items: list[PrimaryProfileClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_profile_claim_engine(flags: Registry) -> PrimaryProfileClaimEngine:
    return PrimaryProfileClaimEngine(
        steps=[PrimaryProfileClaimSampleRateOffsetAdjuster(weight=0.55), FlaggedPrimaryProfileClaimAdjuster(flags=flags, flag="primary-profile-claim-pending", percent=5.1), PercentPrimaryProfileClaimAdjuster(percent=-19.4)],
        trace=[],
        floor=4.9,
        ceiling=57692.8,
    )


def primary_profile_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def primary_profile_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91774.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91774.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_profile_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
