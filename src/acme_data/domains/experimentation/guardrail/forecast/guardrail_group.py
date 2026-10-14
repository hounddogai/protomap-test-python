"""Guardrail groups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GuardrailGroupStatus(StrEnum):
    """Where a guardrail group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailGroup:
    """One guardrail group, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    bytes_scanned: int
    category: str
    status: GuardrailGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailGroupStatus) -> bool:
        match self.status:
            case GuardrailGroupStatus.PLANNED:
                match next_:
                    case GuardrailGroupStatus.SCHEDULED:
                        return True
                return False
            case GuardrailGroupStatus.SCHEDULED:
                match next_:
                    case GuardrailGroupStatus.CANCELLED:
                        return True
                return False
            case GuardrailGroupStatus.IN_PROGRESS:
                match next_:
                    case GuardrailGroupStatus.CANCELLED:
                        return True
                return False
            case GuardrailGroupStatus.COMPLETED:
                match next_:
                    case GuardrailGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> GuardrailGroup:
        return GuardrailGroup(
            code=self.code,
            title=self.title,
            visible=self.visible,
            bytes_scanned=self.bytes_scanned,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_guardrail_group(code: str, title: str) -> GuardrailGroup:
    """Starts a guardrail group in status planned."""
    return GuardrailGroup(
        code=code,
        title=title,
        visible=False,
        bytes_scanned=0,
        category="",
        status=GuardrailGroupStatus.PLANNED,
    )


class GuardrailGroupRule(Protocol):
    """A rule a guardrail group must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailGroup) -> list[str]: ...


@dataclass
class GuardrailGroupRequiredCodeRule:
    message: str

    def check(self, item: GuardrailGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailGroupCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailGroupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GuardrailGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class GuardrailGroupRequiredTitleRule:
    message: str

    def check(self, item: GuardrailGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailGroupValidator:
    """Runs every rule of a guardrail group."""

    rules: list[GuardrailGroupRule]

    def validate(self, item: GuardrailGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_group_validator() -> GuardrailGroupValidator:
    return GuardrailGroupValidator(
        rules=[GuardrailGroupRequiredCodeRule(message="guardrail group needs a value"), GuardrailGroupCodeLengthRule(max_length=86400), GuardrailGroupAllowedTitleRule(allowed=["rolling", "regional", "batched"]), GuardrailGroupRequiredTitleRule(message="guardrail group needs an entry")],
    )


class GuardrailGroupStep(Protocol):
    """One step of the guardrail group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailGroup, value: float) -> float: ...


@dataclass
class MinimumGuardrailGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGuardrailGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGuardrailGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGuardrailGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailGroupEngine:
    """Runs the guardrail group steps in order and keeps a trace of each."""

    steps: list[GuardrailGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GuardrailGroup) -> float:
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

    def evaluate_all(self, items: list[GuardrailGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_guardrail_group_engine(flags: Registry) -> GuardrailGroupEngine:
    return GuardrailGroupEngine(
        steps=[MinimumGuardrailGroupAdjuster(minimum=7.6), TieredGuardrailGroupAdjuster(bounds=[244.0, 4752.0, 5053.0, 6315.0], rates=[1.1, 1.07, 0.99, 0.82]), PercentGuardrailGroupAdjuster(percent=8.0), FlaggedGuardrailGroupAdjuster(flags=flags, flag="guardrail-group-seasonal", percent=5.9)],
        trace=[],
        floor=2.7,
        ceiling=61337.3,
    )


@dataclass
class GuardrailGroupView:
    """How screens and exports show a guardrail group."""

    code: str
    title_text: str
    visible_text: str
    bytes_scanned: str
    category: str
    status_label: str


def to_guardrail_group_view(item: GuardrailGroup) -> GuardrailGroupView:
    return GuardrailGroupView(
        code=item.code,
        title_text=item.title,
        visible_text=f"{item.visible}",
        bytes_scanned=str(item.bytes_scanned),
        category=truncate(item.category, 64),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_group_views(items: list[GuardrailGroup]) -> list[GuardrailGroupView]:
    views: list[GuardrailGroupView] = []
    for item in items:
        views.append(to_guardrail_group_view(item))
    return views


def sum_guardrail_group_view(view: GuardrailGroupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


def probe_guardrail_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_guardrail_group(score: float) -> str:
    """Names the band a guardrail group score falls in."""
    if score < 15.1:
        return "watch"
    if score < 56.4:
        return "critical"
    if score < 84.5:
        return "elevated"
    if score < 93.5:
        return "high"
    return "ok"


def guardrail_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def guardrail_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66724.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66724.0:
            break
        spent += amount
        accepted += 1
    return accepted
