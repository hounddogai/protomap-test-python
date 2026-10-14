"""Budget policies: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetPolicyStatus(StrEnum):
    """Where a budget policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BudgetPolicy:
    """The record of a budget policy and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    priority: int
    label: str
    checksum: str
    reviewer: str
    duration_minutes: int
    score: float
    status: BudgetPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BudgetPolicyStatus) -> bool:
        match self.status:
            case BudgetPolicyStatus.IDLE:
                return next_ == BudgetPolicyStatus.READY or next_ == BudgetPolicyStatus.STOPPED
            case BudgetPolicyStatus.WARMING:
                return next_ == BudgetPolicyStatus.DRAINING
            case BudgetPolicyStatus.READY:
                match next_:
                    case BudgetPolicyStatus.DRAINING | BudgetPolicyStatus.STOPPED:
                        return True
                return False
            case BudgetPolicyStatus.DRAINING:
                match next_:
                    case BudgetPolicyStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) - self.score, 2)

    def copy(self) -> BudgetPolicy:
        return BudgetPolicy(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            priority=self.priority,
            label=self.label,
            checksum=self.checksum,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_policy(code: str, name: str) -> BudgetPolicy:
    """Starts a budget policy in status idle."""
    return BudgetPolicy(
        code=code,
        name=name,
        attributes={},
        priority=0,
        label="",
        checksum="",
        reviewer="",
        duration_minutes=0,
        score=0.0,
        status=BudgetPolicyStatus.IDLE,
    )


class BudgetPolicyRule(Protocol):
    """A rule a budget policy must pass. Check returns its problems, or none."""

    def check(self, item: BudgetPolicy) -> list[str]: ...


@dataclass
class BudgetPolicyRequiredLabelRule:
    message: str

    def check(self, item: BudgetPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetPolicyDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BudgetPolicy) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetPolicyRequiredChecksumRule:
    message: str

    def check(self, item: BudgetPolicy) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetPolicyCodeLengthRule:
    max_length: int

    def check(self, item: BudgetPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetPolicyNameLengthRule:
    max_length: int

    def check(self, item: BudgetPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetPolicyValidator:
    """Runs every rule of a budget policy."""

    rules: list[BudgetPolicyRule]

    def validate(self, item: BudgetPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_policy_validator() -> BudgetPolicyValidator:
    return BudgetPolicyValidator(
        rules=[BudgetPolicyRequiredLabelRule(message="budget policy needs this field"), BudgetPolicyDurationMinutesRangeRule(min=16, max=255), BudgetPolicyRequiredChecksumRule(message="budget policy needs a value"), BudgetPolicyCodeLengthRule(max_length=120), BudgetPolicyNameLengthRule(max_length=86400)],
    )


class BudgetPolicyModifier(Protocol):
    """One step of the budget policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetPolicy, value: float) -> float: ...


@dataclass
class PercentBudgetPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBudgetPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBudgetPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBudgetPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BudgetPolicyDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: BudgetPolicy, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class BudgetPolicyEngine:
    """Runs the budget policy steps in order and keeps a trace of each."""

    steps: list[BudgetPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetPolicy) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_policy_engine(flags: Registry) -> BudgetPolicyEngine:
    return BudgetPolicyEngine(
        steps=[PercentBudgetPolicyAdjuster(percent=17.2), CapBudgetPolicyAdjuster(cap=17559.0), FlaggedBudgetPolicyAdjuster(flags=flags, flag="budget-policy-default", percent=0.0), RoundingBudgetPolicyAdjuster(step=0.1), BudgetPolicyDurationMinutesOffsetAdjuster(weight=0.4)],
        trace=[],
        floor=2.8,
        ceiling=89034.7,
    )


@dataclass
class BudgetPolicyReport:
    """Totals of budget policies by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_budget_policy_report(title: str, items: list[BudgetPolicy], clock: Clock) -> BudgetPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return BudgetPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67014.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67014.0:
            break
        spent += amount
        accepted += 1
    return accepted


def budget_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
