"""Rule set budgets: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetBudgetStatus(StrEnum):
    """Where a rule set budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RuleSetBudget:
    """A rule set budget as the rule set team keeps it."""

    code: str
    name: str
    description: str
    updated_at: int
    version: int
    status: RuleSetBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RuleSetBudgetStatus) -> bool:
        match self.status:
            case RuleSetBudgetStatus.PLANNED:
                return next_ == RuleSetBudgetStatus.IN_PROGRESS or next_ == RuleSetBudgetStatus.COMPLETED
            case RuleSetBudgetStatus.SCHEDULED:
                match next_:
                    case RuleSetBudgetStatus.CANCELLED:
                        return True
                return False
            case RuleSetBudgetStatus.IN_PROGRESS:
                return next_ == RuleSetBudgetStatus.COMPLETED
            case RuleSetBudgetStatus.COMPLETED:
                return next_ == RuleSetBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: RuleSetBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.version) - float(self.updated_at), 2)

    def copy(self) -> RuleSetBudget:
        return RuleSetBudget(
            code=self.code,
            name=self.name,
            description=self.description,
            updated_at=self.updated_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_budget(code: str, name: str) -> RuleSetBudget:
    """Starts a rule set budget in status planned."""
    return RuleSetBudget(
        code=code,
        name=name,
        description="",
        updated_at=0,
        version=0,
        status=RuleSetBudgetStatus.PLANNED,
    )


class RuleSetBudgetRule(Protocol):
    """A rule a rule set budget must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetBudget) -> list[str]: ...


@dataclass
class RuleSetBudgetRequiredDescriptionRule:
    message: str

    def check(self, item: RuleSetBudget) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetBudgetCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBudgetNameLengthRule:
    max_length: int

    def check(self, item: RuleSetBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBudgetValidator:
    """Runs every rule of a rule set budget."""

    rules: list[RuleSetBudgetRule]

    def validate(self, item: RuleSetBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_budget_validator() -> RuleSetBudgetValidator:
    return RuleSetBudgetValidator(
        rules=[RuleSetBudgetRequiredDescriptionRule(message="rule set budget needs an entry"), RuleSetBudgetCodeLengthRule(max_length=86400), RuleSetBudgetNameLengthRule(max_length=3600)],
    )


class RuleSetBudgetStep(Protocol):
    """One step of the rule set budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetBudget, value: float) -> float: ...


@dataclass
class PercentRuleSetBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRuleSetBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRuleSetBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetBudgetVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RuleSetBudget, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RuleSetBudgetEngine:
    """Runs the rule set budget steps in order and keeps a trace of each."""

    steps: list[RuleSetBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetBudget) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RuleSetBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_budget_engine() -> RuleSetBudgetEngine:
    return RuleSetBudgetEngine(
        steps=[PercentRuleSetBudgetAdjuster(percent=-14.2), CapRuleSetBudgetAdjuster(cap=48893.0), RoundingRuleSetBudgetAdjuster(step=5.0), MinimumRuleSetBudgetAdjuster(minimum=9.6), RuleSetBudgetVersionOffsetAdjuster(weight=1.28)],
        trace=[],
        floor=0.1,
        ceiling=76758.5,
    )


def probe_rule_set_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rule_set_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rule_set_budget_code(code: str) -> str:
    """Puts a rule set budget code in its canonical RSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSB-"):
        return clean
    return f"RSB-{clean.replace(' ', '-')}"
