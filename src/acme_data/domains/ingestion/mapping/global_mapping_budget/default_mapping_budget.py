"""Default mapping budgets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class DefaultMappingBudgetStatus(StrEnum):
    """Where a default mapping budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultMappingBudget:
    """The record of a default mapping budget and its current status."""

    code: str
    title: str
    label: str
    maximum: float
    margin: float
    retries: int
    minimum: float
    amount: float
    duration_minutes: int
    pinned: bool
    status: DefaultMappingBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMappingBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultMappingBudgetStatus) -> bool:
        match self.status:
            case DefaultMappingBudgetStatus.OPEN:
                return next_ == DefaultMappingBudgetStatus.ARCHIVED
            case DefaultMappingBudgetStatus.IN_REVIEW:
                match next_:
                    case DefaultMappingBudgetStatus.REOPENED:
                        return True
                return False
            case DefaultMappingBudgetStatus.RESOLVED:
                return next_ == DefaultMappingBudgetStatus.REOPENED or next_ == DefaultMappingBudgetStatus.ARCHIVED
            case DefaultMappingBudgetStatus.REOPENED:
                match next_:
                    case DefaultMappingBudgetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultMappingBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default mapping budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default mapping budget'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.retries) - float(self.duration_minutes), 2)

    def copy(self) -> DefaultMappingBudget:
        return DefaultMappingBudget(
            code=self.code,
            title=self.title,
            label=self.label,
            maximum=self.maximum,
            margin=self.margin,
            retries=self.retries,
            minimum=self.minimum,
            amount=self.amount,
            duration_minutes=self.duration_minutes,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_mapping_budget(code: str, title: str) -> DefaultMappingBudget:
    """Starts a default mapping budget in status open."""
    return DefaultMappingBudget(
        code=code,
        title=title,
        label="",
        maximum=0.0,
        margin=0.0,
        retries=0,
        minimum=0.0,
        amount=0.0,
        duration_minutes=0,
        pinned=False,
        status=DefaultMappingBudgetStatus.OPEN,
    )


class DefaultMappingBudgetRule(Protocol):
    """A rule a default mapping budget must pass. Check returns its problems, or none."""

    def check(self, item: DefaultMappingBudget) -> list[str]: ...


@dataclass
class DefaultMappingBudgetRequiredTitleRule:
    message: str

    def check(self, item: DefaultMappingBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultMappingBudgetTitleLengthRule:
    max_length: int

    def check(self, item: DefaultMappingBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultMappingBudgetMarginRangeRule:
    min: float
    max: float

    def check(self, item: DefaultMappingBudget) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultMappingBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultMappingBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class DefaultMappingBudgetValidator:
    """Runs every rule of a default mapping budget."""

    rules: list[DefaultMappingBudgetRule]

    def validate(self, item: DefaultMappingBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultMappingBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultMappingBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_mapping_budget_validator() -> DefaultMappingBudgetValidator:
    return DefaultMappingBudgetValidator(
        rules=[DefaultMappingBudgetRequiredTitleRule(message="default mapping budget needs an entry"), DefaultMappingBudgetTitleLengthRule(max_length=86400), DefaultMappingBudgetMarginRangeRule(min=8.8, max=3579.5), DefaultMappingBudgetAllowedCodeRule(allowed=["rolling"])],
    )


class DefaultMappingBudgetModifier(Protocol):
    """One step of the default mapping budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultMappingBudget, value: float) -> float: ...


@dataclass
class TieredDefaultMappingBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultMappingBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultMappingBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultMappingBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultMappingBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultMappingBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDefaultMappingBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultMappingBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultMappingBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultMappingBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultMappingBudgetEngine:
    """Runs the default mapping budget steps in order and keeps a trace of each."""

    steps: list[DefaultMappingBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultMappingBudget) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[DefaultMappingBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_mapping_budget_engine(flags: Registry) -> DefaultMappingBudgetEngine:
    return DefaultMappingBudgetEngine(
        steps=[TieredDefaultMappingBudgetAdjuster(bounds=[244.0, 4162.0, 6519.0, 6617.0], rates=[0.95, 1.15, 0.98, 0.98]), PercentDefaultMappingBudgetAdjuster(percent=-24.6), FlaggedDefaultMappingBudgetAdjuster(flags=flags, flag="default-mapping-budget-regional", percent=-5.7), TitleDefaultMappingBudgetAdjuster(factors={"south": 0.92, "online": 0.99}), CapDefaultMappingBudgetAdjuster(cap=36633.0)],
        trace=[],
        floor=2.9,
        ceiling=90575.5,
    )


@dataclass
class DefaultMappingBudgetView:
    """How screens and exports show a default mapping budget."""

    code: str
    title: str
    label: str
    maximum: str
    margin: str
    retries: str
    minimum_text: str
    amount_text: str
    duration_minutes: str
    pinned_text: str
    status_label: str


def to_default_mapping_budget_view(item: DefaultMappingBudget) -> DefaultMappingBudgetView:
    return DefaultMappingBudgetView(
        code=item.code,
        title=item.title,
        label=truncate(item.label, 80),
        maximum=format(item.maximum, ".2f"),
        margin=format(item.margin, ".2f"),
        retries=str(item.retries),
        minimum_text=format(item.minimum, ".2f"),
        amount_text=format(item.amount, ".2f"),
        duration_minutes=str(item.duration_minutes),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_default_mapping_budget_views(items: list[DefaultMappingBudget]) -> list[DefaultMappingBudgetView]:
    views: list[DefaultMappingBudgetView] = []
    for item in items:
        views.append(to_default_mapping_budget_view(item))
    return views


def sum_default_mapping_budget_view(view: DefaultMappingBudgetView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries)
    return parsed_maximum + parsed_margin + float(parsed_retries)


def default_mapping_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16589.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16589.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_mapping_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
