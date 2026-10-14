"""Dead letter targets: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeadLetterTargetStatus(StrEnum):
    """Where a dead letter target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterTarget:
    """One dead letter target, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    dataset_id: str
    region: str
    active: bool
    category: str
    maximum: float
    contact_email: str
    limit: int
    drift: float
    status: DeadLetterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterTargetStatus) -> bool:
        match self.status:
            case DeadLetterTargetStatus.PROPOSED:
                match next_:
                    case DeadLetterTargetStatus.APPROVED | DeadLetterTargetStatus.WITHDRAWN:
                        return True
                return False
            case DeadLetterTargetStatus.APPROVED:
                return next_ == DeadLetterTargetStatus.REJECTED or next_ == DeadLetterTargetStatus.WITHDRAWN
            case DeadLetterTargetStatus.REJECTED:
                return next_ == DeadLetterTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeadLetterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dead letter target'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.limit) - self.maximum, 2)

    def copy(self) -> DeadLetterTarget:
        return DeadLetterTarget(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            dataset_id=self.dataset_id,
            region=self.region,
            active=self.active,
            category=self.category,
            maximum=self.maximum,
            contact_email=self.contact_email,
            limit=self.limit,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dead_letter_target(code: str, name: str) -> DeadLetterTarget:
    """Starts a dead letter target in status proposed."""
    return DeadLetterTarget(
        code=code,
        name=name,
        owner_id="",
        dataset_id="",
        region="",
        active=False,
        category="",
        maximum=0.0,
        contact_email="",
        limit=0,
        drift=0.0,
        status=DeadLetterTargetStatus.PROPOSED,
    )


class DeadLetterTargetRule(Protocol):
    """A rule a dead letter target must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterTarget) -> list[str]: ...


@dataclass
class DeadLetterTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: DeadLetterTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterTargetLimitRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterTarget) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterTargetCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterTargetValidator:
    """Runs every rule of a dead letter target."""

    rules: list[DeadLetterTargetRule]

    def validate(self, item: DeadLetterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_target_validator() -> DeadLetterTargetValidator:
    return DeadLetterTargetValidator(
        rules=[DeadLetterTargetRequiredDatasetIdRule(message="dead letter target needs a value"), DeadLetterTargetLimitRangeRule(min=16, max=16), DeadLetterTargetCodePrefixRule(prefix="REF")],
    )


class DeadLetterTargetFactor(Protocol):
    """One step of the dead letter target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterTarget, value: float) -> float: ...


@dataclass
class MinimumDeadLetterTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDeadLetterTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDeadLetterTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterTargetEngine:
    """Runs the dead letter target steps in order and keeps a trace of each."""

    steps: list[DeadLetterTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterTarget) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DeadLetterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_target_engine() -> DeadLetterTargetEngine:
    return DeadLetterTargetEngine(
        steps=[MinimumDeadLetterTargetAdjuster(minimum=21.6), RoundingDeadLetterTargetAdjuster(step=0.1), PercentDeadLetterTargetAdjuster(percent=-9.8)],
        trace=[],
        floor=4.5,
        ceiling=52984.2,
    )


def normalize_dead_letter_target_code(code: str) -> str:
    """Puts a dead letter target code in its canonical DLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLT-"):
        return clean
    return f"DLT-{clean.replace(' ', '-')}"


def probe_dead_letter_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_dead_letter_target(score: float) -> str:
    """Names the band a dead letter target score falls in."""
    if score < 3.5:
        return "minimal"
    if score < 12.9:
        return "medium"
    if score < 14.6:
        return "ok"
    return "critical"
