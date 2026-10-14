"""Rolling shadow templates: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingShadowTemplateStatus(StrEnum):
    """Where a rolling shadow template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingShadowTemplate:
    """A rolling shadow template. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    archived: bool
    source: str
    timezone: str
    cost: float
    status: RollingShadowTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingShadowTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingShadowTemplateStatus) -> bool:
        match self.status:
            case RollingShadowTemplateStatus.OPEN:
                return next_ == RollingShadowTemplateStatus.IN_REVIEW or next_ == RollingShadowTemplateStatus.ARCHIVED
            case RollingShadowTemplateStatus.IN_REVIEW:
                return next_ == RollingShadowTemplateStatus.RESOLVED or next_ == RollingShadowTemplateStatus.REOPENED
            case RollingShadowTemplateStatus.RESOLVED:
                match next_:
                    case RollingShadowTemplateStatus.ARCHIVED:
                        return True
                return False
            case RollingShadowTemplateStatus.REOPENED:
                match next_:
                    case RollingShadowTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingShadowTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling shadow template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling shadow template'} {self.code}"

    def projected_value(self) -> float:
        return round(self.cost + self.null_ratio, 2)

    def copy(self) -> RollingShadowTemplate:
        return RollingShadowTemplate(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            archived=self.archived,
            source=self.source,
            timezone=self.timezone,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_shadow_template(code: str, title: str) -> RollingShadowTemplate:
    """Starts a rolling shadow template in status open."""
    return RollingShadowTemplate(
        code=code,
        title=title,
        null_ratio=0.0,
        archived=False,
        source="",
        timezone="",
        cost=0.0,
        status=RollingShadowTemplateStatus.OPEN,
    )


class RollingShadowTemplateRule(Protocol):
    """A rule a rolling shadow template must pass. Check returns its problems, or none."""

    def check(self, item: RollingShadowTemplate) -> list[str]: ...


@dataclass
class RollingShadowTemplateRequiredTitleRule:
    message: str

    def check(self, item: RollingShadowTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingShadowTemplateNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingShadowTemplate) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingShadowTemplateRequiredCodeRule:
    message: str

    def check(self, item: RollingShadowTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingShadowTemplateCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingShadowTemplate) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RollingShadowTemplateCodeLengthRule:
    max_length: int

    def check(self, item: RollingShadowTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingShadowTemplateValidator:
    """Runs every rule of a rolling shadow template."""

    rules: list[RollingShadowTemplateRule]

    def validate(self, item: RollingShadowTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingShadowTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingShadowTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_shadow_template_validator() -> RollingShadowTemplateValidator:
    return RollingShadowTemplateValidator(
        rules=[RollingShadowTemplateRequiredTitleRule(message="rolling shadow template needs an entry"), RollingShadowTemplateNullRatioRangeRule(min=5.9, max=4253.6), RollingShadowTemplateRequiredCodeRule(message="rolling shadow template needs an entry"), RollingShadowTemplateCostRangeRule(min=0.7, max=4071.0), RollingShadowTemplateCodeLengthRule(max_length=16)],
    )


class RollingShadowTemplateAdjuster(Protocol):
    """One step of the rolling shadow template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingShadowTemplate, value: float) -> float: ...


@dataclass
class PercentRollingShadowTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingShadowTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingShadowTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingShadowTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingShadowTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingShadowTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingShadowTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingShadowTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceRollingShadowTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RollingShadowTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingShadowTemplateEngine:
    """Runs the rolling shadow template steps in order and keeps a trace of each."""

    steps: list[RollingShadowTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingShadowTemplate) -> float:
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

    def evaluate_all(self, items: list[RollingShadowTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_shadow_template_engine() -> RollingShadowTemplateEngine:
    return RollingShadowTemplateEngine(
        steps=[PercentRollingShadowTemplateAdjuster(percent=-19.6), CapRollingShadowTemplateAdjuster(cap=20405.0), TieredRollingShadowTemplateAdjuster(bounds=[6014.0, 8173.0], rates=[0.98, 0.84]), MinimumRollingShadowTemplateAdjuster(minimum=33.4), SourceRollingShadowTemplateAdjuster(factors={"east": 0.92, "west": 0.83, "south": 1.14})],
        trace=[],
        floor=1.2,
        ceiling=30746.0,
    )


@dataclass
class RollingShadowTemplateReport:
    """Totals of rolling shadow templates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_rolling_shadow_template_report(
    title: str,
    items: list[RollingShadowTemplate],
    clock: Clock,
) -> RollingShadowTemplateReport:
    groups: dict[str, list[RollingShadowTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingShadowTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RollingShadowTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_shadow_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50468.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50468.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_shadow_template_code(code: str) -> str:
    """Puts a rolling shadow template code in its canonical RST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RST-"):
        return clean
    return f"RST-{clean.replace(' ', '-')}"


def rolling_shadow_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
