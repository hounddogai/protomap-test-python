"""Training run quotas: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TrainingRunQuotaStatus(StrEnum):
    """Where a training run quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TrainingRunQuota:
    """A training run quota as the training run team keeps it."""

    code: str
    title: str
    pinned: bool
    retries: int
    currency: str
    updated_at: int
    owner_team: str
    maximum: float
    status: TrainingRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunQuotaStatus) -> bool:
        match self.status:
            case TrainingRunQuotaStatus.REQUESTED:
                return next_ == TrainingRunQuotaStatus.GRANTED
            case TrainingRunQuotaStatus.GRANTED:
                return next_ == TrainingRunQuotaStatus.REVOKED
            case TrainingRunQuotaStatus.REVOKED:
                match next_:
                    case TrainingRunQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'training run quota'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.updated_at) - self.maximum, 2)

    def copy(self) -> TrainingRunQuota:
        return TrainingRunQuota(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            retries=self.retries,
            currency=self.currency,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_training_run_quota(code: str, title: str) -> TrainingRunQuota:
    """Starts a training run quota in status requested."""
    return TrainingRunQuota(
        code=code,
        title=title,
        pinned=False,
        retries=0,
        currency="",
        updated_at=0,
        owner_team="",
        maximum=0.0,
        status=TrainingRunQuotaStatus.REQUESTED,
    )


class TrainingRunQuotaRule(Protocol):
    """A rule a training run quota must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunQuota) -> list[str]: ...


@dataclass
class TrainingRunQuotaTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunQuotaMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunQuota) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunQuotaCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunQuotaRequiredOwnerTeamRule:
    message: str

    def check(self, item: TrainingRunQuota) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunQuotaUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunQuota) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunQuotaValidator:
    """Runs every rule of a training run quota."""

    rules: list[TrainingRunQuotaRule]

    def validate(self, item: TrainingRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_quota_validator() -> TrainingRunQuotaValidator:
    return TrainingRunQuotaValidator(
        rules=[TrainingRunQuotaTitleLengthRule(max_length=80), TrainingRunQuotaMaximumRangeRule(min=8.8, max=3136.9), TrainingRunQuotaCodeLengthRule(max_length=255), TrainingRunQuotaRequiredOwnerTeamRule(message="training run quota needs an entry"), TrainingRunQuotaUpdatedAtRangeRule(min=16, max=86400)],
    )


class TrainingRunQuotaAdjuster(Protocol):
    """One step of the training run quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunQuota, value: float) -> float: ...


@dataclass
class FlaggedTrainingRunQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTrainingRunQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamTrainingRunQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TrainingRunQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTrainingRunQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTrainingRunQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunQuotaUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: TrainingRunQuota, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TrainingRunQuotaEngine:
    """Runs the training run quota steps in order and keeps a trace of each."""

    steps: list[TrainingRunQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TrainingRunQuota) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_training_run_quota_engine(flags: Registry) -> TrainingRunQuotaEngine:
    return TrainingRunQuotaEngine(
        steps=[FlaggedTrainingRunQuotaAdjuster(flags=flags, flag="training-run-quota-batched", percent=2.5), PercentTrainingRunQuotaAdjuster(percent=19.0), OwnerTeamTrainingRunQuotaAdjuster(factors={"central": 1.2}), RoundingTrainingRunQuotaAdjuster(step=5.0), MinimumTrainingRunQuotaAdjuster(minimum=11.5), TrainingRunQuotaUpdatedAtOffsetAdjuster(weight=1.94)],
        trace=[],
        floor=2.4,
        ceiling=29272.7,
    )


def merge_training_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_training_run_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55900.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55900.0:
            break
        spent += amount
        accepted += 1
    return accepted
