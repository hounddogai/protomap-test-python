"""Legacy expectation agreements: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyExpectationAgreementStatus(StrEnum):
    """Where a legacy expectation agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyExpectationAgreement:
    """A legacy expectation agreement as the expectation team keeps it."""

    code: str
    title: str
    version: int
    batch_size: int
    schema_version: int
    budget: float
    contact_email: str
    discount: float
    capacity: int
    null_ratio: float
    status: LegacyExpectationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExpectationAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyExpectationAgreementStatus) -> bool:
        match self.status:
            case LegacyExpectationAgreementStatus.DRAFT:
                return next_ == LegacyExpectationAgreementStatus.SUSPENDED
            case LegacyExpectationAgreementStatus.PENDING:
                return next_ == LegacyExpectationAgreementStatus.CLOSED
            case LegacyExpectationAgreementStatus.ACTIVE:
                match next_:
                    case LegacyExpectationAgreementStatus.CLOSED:
                        return True
                return False
            case LegacyExpectationAgreementStatus.SUSPENDED:
                return next_ == LegacyExpectationAgreementStatus.CLOSED
        return False

    def move_to(self, next_: LegacyExpectationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy expectation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) + self.budget, 2)

    def copy(self) -> LegacyExpectationAgreement:
        return LegacyExpectationAgreement(
            code=self.code,
            title=self.title,
            version=self.version,
            batch_size=self.batch_size,
            schema_version=self.schema_version,
            budget=self.budget,
            contact_email=self.contact_email,
            discount=self.discount,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_expectation_agreement(code: str, title: str) -> LegacyExpectationAgreement:
    """Starts a legacy expectation agreement in status draft."""
    return LegacyExpectationAgreement(
        code=code,
        title=title,
        version=0,
        batch_size=0,
        schema_version=0,
        budget=0.0,
        contact_email="",
        discount=0.0,
        capacity=0,
        null_ratio=0.0,
        status=LegacyExpectationAgreementStatus.DRAFT,
    )


class LegacyExpectationAgreementAdjuster(Protocol):
    """One step of the legacy expectation agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExpectationAgreement, value: float) -> float: ...


@dataclass
class PercentLegacyExpectationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyExpectationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyExpectationAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyExpectationAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleLegacyExpectationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyExpectationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLegacyExpectationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExpectationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyExpectationAgreementEngine:
    """Runs the legacy expectation agreement steps in order and keeps a trace of each."""

    steps: list[LegacyExpectationAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyExpectationAgreement) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyExpectationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_expectation_agreement_engine(flags: Registry) -> LegacyExpectationAgreementEngine:
    return LegacyExpectationAgreementEngine(
        steps=[PercentLegacyExpectationAgreementAdjuster(percent=-0.1), MinimumLegacyExpectationAgreementAdjuster(minimum=11.1), TitleLegacyExpectationAgreementAdjuster(factors={"east": 1.27, "central": 0.92, "online": 0.88}), FlaggedLegacyExpectationAgreementAdjuster(flags=flags, flag="legacy-expectation-agreement-primary", percent=0.8)],
        trace=[],
        floor=3.1,
        ceiling=86683.9,
    )


def probe_legacy_expectation_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-expectation-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_expectation_agreement_code(code: str) -> str:
    """Puts a legacy expectation agreement code in its canonical LEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEA-"):
        return clean
    return f"LEA-{clean.replace(' ', '-')}"


def legacy_expectation_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_expectation_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41243.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41243.0:
            break
        spent += amount
        accepted += 1
    return accepted
