"""Global rollback digests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalRollbackDigestStatus(StrEnum):
    """Where a global rollback digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalRollbackDigest:
    """A global rollback digest as the rollback team keeps it."""

    code: str
    name: str
    attempts: int
    rate: float
    active: bool
    row_count: int
    ceiling: float
    quantity: int
    unit: str
    status: GlobalRollbackDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRollbackDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalRollbackDigestStatus) -> bool:
        match self.status:
            case GlobalRollbackDigestStatus.NEW:
                return next_ == GlobalRollbackDigestStatus.RUNNING
            case GlobalRollbackDigestStatus.QUEUED:
                match next_:
                    case GlobalRollbackDigestStatus.RUNNING | GlobalRollbackDigestStatus.DONE:
                        return True
                return False
            case GlobalRollbackDigestStatus.RUNNING:
                match next_:
                    case GlobalRollbackDigestStatus.DONE | GlobalRollbackDigestStatus.FAILED:
                        return True
                return False
            case GlobalRollbackDigestStatus.DONE:
                return next_ == GlobalRollbackDigestStatus.FAILED
        return False

    def move_to(self, next_: GlobalRollbackDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rollback digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(self.rate - float(self.row_count), 2)

    def copy(self) -> GlobalRollbackDigest:
        return GlobalRollbackDigest(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            rate=self.rate,
            active=self.active,
            row_count=self.row_count,
            ceiling=self.ceiling,
            quantity=self.quantity,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_rollback_digest(code: str, name: str) -> GlobalRollbackDigest:
    """Starts a global rollback digest in status new."""
    return GlobalRollbackDigest(
        code=code,
        name=name,
        attempts=0,
        rate=0.0,
        active=False,
        row_count=0,
        ceiling=0.0,
        quantity=0,
        unit="",
        status=GlobalRollbackDigestStatus.NEW,
    )


class GlobalRollbackDigestRule(Protocol):
    """A rule a global rollback digest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRollbackDigest) -> list[str]: ...


@dataclass
class GlobalRollbackDigestRequiredUnitRule:
    message: str

    def check(self, item: GlobalRollbackDigest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRollbackDigestRequiredCodeRule:
    message: str

    def check(self, item: GlobalRollbackDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRollbackDigestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRollbackDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRollbackDigestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalRollbackDigest) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalRollbackDigestCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRollbackDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRollbackDigestUnitLengthRule:
    max_length: int

    def check(self, item: GlobalRollbackDigest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRollbackDigestValidator:
    """Runs every rule of a global rollback digest."""

    rules: list[GlobalRollbackDigestRule]

    def validate(self, item: GlobalRollbackDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalRollbackDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRollbackDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rollback_digest_validator() -> GlobalRollbackDigestValidator:
    return GlobalRollbackDigestValidator(
        rules=[GlobalRollbackDigestRequiredUnitRule(message="global rollback digest needs this field"), GlobalRollbackDigestRequiredCodeRule(message="global rollback digest needs this field"), GlobalRollbackDigestCodePrefixRule(prefix="OPS"), GlobalRollbackDigestCeilingRangeRule(min=6.4, max=2097.9), GlobalRollbackDigestCodeLengthRule(max_length=32), GlobalRollbackDigestUnitLengthRule(max_length=1000)],
    )


class GlobalRollbackDigestAdjuster(Protocol):
    """One step of the global rollback digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRollbackDigest, value: float) -> float: ...


@dataclass
class MinimumGlobalRollbackDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalRollbackDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalRollbackDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRollbackDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalRollbackDigestRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: GlobalRollbackDigest, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentGlobalRollbackDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalRollbackDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitGlobalRollbackDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: GlobalRollbackDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalRollbackDigestEngine:
    """Runs the global rollback digest steps in order and keeps a trace of each."""

    steps: list[GlobalRollbackDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalRollbackDigest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRollbackDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_rollback_digest_engine() -> GlobalRollbackDigestEngine:
    return GlobalRollbackDigestEngine(
        steps=[MinimumGlobalRollbackDigestAdjuster(minimum=2.1), RoundingGlobalRollbackDigestAdjuster(step=1.0), GlobalRollbackDigestRowCountOffsetAdjuster(weight=0.33), PercentGlobalRollbackDigestAdjuster(percent=19.4), UnitGlobalRollbackDigestAdjuster(factors={"north": 1.31, "south": 0.9, "west": 1.34})],
        trace=[],
        floor=0.3,
        ceiling=74820.4,
    )


@dataclass
class GlobalRollbackDigestView:
    """How screens and exports show a global rollback digest."""

    code: str
    name: str
    attempts_text: str
    rate_text: str
    active: str
    row_count: str
    ceiling_text: str
    quantity: str
    unit_text: str
    status_label: str


def to_global_rollback_digest_view(item: GlobalRollbackDigest) -> GlobalRollbackDigestView:
    return GlobalRollbackDigestView(
        code=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        rate_text=format(item.rate, ".2f"),
        active=f"{item.active}",
        row_count=str(item.row_count),
        ceiling_text=format(item.ceiling, ".2f"),
        quantity=str(item.quantity),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_global_rollback_digest_views(items: list[GlobalRollbackDigest]) -> list[GlobalRollbackDigestView]:
    views: list[GlobalRollbackDigestView] = []
    for item in items:
        views.append(to_global_rollback_digest_view(item))
    return views


def sum_global_rollback_digest_view(view: GlobalRollbackDigestView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_rate = float(view.rate_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_attempts) + parsed_rate + float(parsed_row_count)


def global_rollback_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24210.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24210.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_rollback_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_rollback_digest(score: float) -> str:
    """Names the band a global rollback digest score falls in."""
    if score < 16.9:
        return "elevated"
    if score < 41.2:
        return "critical"
    if score < 81.3:
        return "high"
    return "minimal"


def global_rollback_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
