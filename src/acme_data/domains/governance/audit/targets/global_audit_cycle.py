"""Global audit cycles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalAuditCycleStatus(StrEnum):
    """Where a global audit cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalAuditCycle:
    """A global audit cycle as the audit team keeps it."""

    code: str
    label: str
    country: str
    attempts: int
    grace_days: int
    model_id: str
    score: float
    status: GlobalAuditCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAuditCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalAuditCycleStatus) -> bool:
        match self.status:
            case GlobalAuditCycleStatus.REQUESTED:
                match next_:
                    case GlobalAuditCycleStatus.EXPIRED:
                        return True
                return False
            case GlobalAuditCycleStatus.GRANTED:
                return next_ == GlobalAuditCycleStatus.EXPIRED
            case GlobalAuditCycleStatus.REVOKED:
                match next_:
                    case GlobalAuditCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAuditCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global audit cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.attempts) + self.score, 2)

    def copy(self) -> GlobalAuditCycle:
        return GlobalAuditCycle(
            code=self.code,
            label=self.label,
            country=self.country,
            attempts=self.attempts,
            grace_days=self.grace_days,
            model_id=self.model_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_audit_cycle(code: str, label: str) -> GlobalAuditCycle:
    """Starts a global audit cycle in status requested."""
    return GlobalAuditCycle(
        code=code,
        label=label,
        country="",
        attempts=0,
        grace_days=0,
        model_id="",
        score=0.0,
        status=GlobalAuditCycleStatus.REQUESTED,
    )


class GlobalAuditCycleRule(Protocol):
    """A rule a global audit cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAuditCycle) -> list[str]: ...


@dataclass
class GlobalAuditCycleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: GlobalAuditCycle) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalAuditCycleRequiredModelIdRule:
    message: str

    def check(self, item: GlobalAuditCycle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAuditCycleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalAuditCycle) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class GlobalAuditCycleRequiredCountryRule:
    message: str

    def check(self, item: GlobalAuditCycle) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAuditCycleLabelLengthRule:
    max_length: int

    def check(self, item: GlobalAuditCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAuditCycleValidator:
    """Runs every rule of a global audit cycle."""

    rules: list[GlobalAuditCycleRule]

    def validate(self, item: GlobalAuditCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalAuditCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAuditCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_audit_cycle_validator() -> GlobalAuditCycleValidator:
    return GlobalAuditCycleValidator(
        rules=[GlobalAuditCycleAttemptsRangeRule(min=255, max=1000), GlobalAuditCycleRequiredModelIdRule(message="global audit cycle needs an entry"), GlobalAuditCycleGraceDaysRangeRule(min=32, max=86400), GlobalAuditCycleRequiredCountryRule(message="global audit cycle needs an entry"), GlobalAuditCycleLabelLengthRule(max_length=64)],
    )


class GlobalAuditCycleModifier(Protocol):
    """One step of the global audit cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalAuditCycle, value: float) -> float: ...


@dataclass
class RoundingGlobalAuditCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalAuditCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalAuditCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalAuditCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalAuditCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalAuditCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalAuditCycleAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: GlobalAuditCycle, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CountryGlobalAuditCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalAuditCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalAuditCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalAuditCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalAuditCycleEngine:
    """Runs the global audit cycle steps in order and keeps a trace of each."""

    steps: list[GlobalAuditCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalAuditCycle) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalAuditCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_audit_cycle_engine(flags: Registry) -> GlobalAuditCycleEngine:
    return GlobalAuditCycleEngine(
        steps=[RoundingGlobalAuditCycleAdjuster(step=0.05), PercentGlobalAuditCycleAdjuster(percent=5.8), FlaggedGlobalAuditCycleAdjuster(flags=flags, flag="global-audit-cycle-tiered", percent=3.4), GlobalAuditCycleAttemptsOffsetAdjuster(weight=0.82), CountryGlobalAuditCycleAdjuster(factors={"central": 1.18}), MinimumGlobalAuditCycleAdjuster(minimum=6.6)],
        trace=[],
        floor=2.9,
        ceiling=97626.6,
    )


@dataclass
class GlobalAuditCycleView:
    """How screens and exports show a global audit cycle."""

    code: str
    label: str
    country_text: str
    attempts: str
    grace_days: str
    model_id_text: str
    score: str
    status_label: str


def to_global_audit_cycle_view(item: GlobalAuditCycle) -> GlobalAuditCycleView:
    return GlobalAuditCycleView(
        code=item.code,
        label=item.label,
        country_text=item.country,
        attempts=str(item.attempts),
        grace_days=str(item.grace_days),
        model_id_text=item.model_id,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_audit_cycle_views(items: list[GlobalAuditCycle]) -> list[GlobalAuditCycleView]:
    views: list[GlobalAuditCycleView] = []
    for item in items:
        views.append(to_global_audit_cycle_view(item))
    return views


def sum_global_audit_cycle_view(view: GlobalAuditCycleView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_grace_days = int(view.grace_days)
    parsed_score = float(view.score)
    return float(parsed_attempts) + float(parsed_grace_days) + parsed_score


def global_audit_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def global_audit_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_audit_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_global_audit_cycle(score: float) -> str:
    """Names the band a global audit cycle score falls in."""
    if score < 45.7:
        return "elevated"
    if score < 51.9:
        return "high"
    if score < 64.6:
        return "minimal"
    return "ok"
