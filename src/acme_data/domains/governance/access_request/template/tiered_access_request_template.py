"""Tiered access request templates: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredAccessRequestTemplateStatus(StrEnum):
    """Where a tiered access request template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredAccessRequestTemplate:
    """A tiered access request template as the access request team keeps it."""

    code: str
    name: str
    minimum: float
    summary: str
    phone: str
    floor_value: float
    reviewer: str
    batch_size: int
    status: TieredAccessRequestTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAccessRequestTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredAccessRequestTemplateStatus) -> bool:
        match self.status:
            case TieredAccessRequestTemplateStatus.CREATED:
                match next_:
                    case TieredAccessRequestTemplateStatus.VALIDATED | TieredAccessRequestTemplateStatus.RETIRED:
                        return True
                return False
            case TieredAccessRequestTemplateStatus.VALIDATED:
                return next_ == TieredAccessRequestTemplateStatus.RETIRED
            case TieredAccessRequestTemplateStatus.PUBLISHED:
                return next_ == TieredAccessRequestTemplateStatus.RETIRED
        return False

    def move_to(self, next_: TieredAccessRequestTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered access request template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.minimum * self.floor_value, 2)

    def copy(self) -> TieredAccessRequestTemplate:
        return TieredAccessRequestTemplate(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            summary=self.summary,
            phone=self.phone,
            floor_value=self.floor_value,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_access_request_template(code: str, name: str) -> TieredAccessRequestTemplate:
    """Starts a tiered access request template in status created."""
    return TieredAccessRequestTemplate(
        code=code,
        name=name,
        minimum=0.0,
        summary="",
        phone="",
        floor_value=0.0,
        reviewer="",
        batch_size=0,
        status=TieredAccessRequestTemplateStatus.CREATED,
    )


class TieredAccessRequestTemplateRule(Protocol):
    """A rule a tiered access request template must pass. Check returns its problems, or none."""

    def check(self, item: TieredAccessRequestTemplate) -> list[str]: ...


@dataclass
class TieredAccessRequestTemplateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TieredAccessRequestTemplate) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class TieredAccessRequestTemplateCodeLengthRule:
    max_length: int

    def check(self, item: TieredAccessRequestTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAccessRequestTemplateRequiredPhoneRule:
    message: str

    def check(self, item: TieredAccessRequestTemplate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAccessRequestTemplateRequiredCodeRule:
    message: str

    def check(self, item: TieredAccessRequestTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAccessRequestTemplateValidator:
    """Runs every rule of a tiered access request template."""

    rules: list[TieredAccessRequestTemplateRule]

    def validate(self, item: TieredAccessRequestTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAccessRequestTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAccessRequestTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_access_request_template_validator() -> TieredAccessRequestTemplateValidator:
    return TieredAccessRequestTemplateValidator(
        rules=[TieredAccessRequestTemplateMinimumRangeRule(min=6.5, max=1560.3), TieredAccessRequestTemplateCodeLengthRule(max_length=255), TieredAccessRequestTemplateRequiredPhoneRule(message="tiered access request template needs this field"), TieredAccessRequestTemplateRequiredCodeRule(message="tiered access request template needs an entry")],
    )


class TieredAccessRequestTemplateStep(Protocol):
    """One step of the tiered access request template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAccessRequestTemplate, value: float) -> float: ...


@dataclass
class CapTieredAccessRequestTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredAccessRequestTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredAccessRequestTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredAccessRequestTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredAccessRequestTemplateBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: TieredAccessRequestTemplate, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentTieredAccessRequestTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredAccessRequestTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAccessRequestTemplateEngine:
    """Runs the tiered access request template steps in order and keeps a trace of each."""

    steps: list[TieredAccessRequestTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredAccessRequestTemplate) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[TieredAccessRequestTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_access_request_template_engine() -> TieredAccessRequestTemplateEngine:
    return TieredAccessRequestTemplateEngine(
        steps=[CapTieredAccessRequestTemplateAdjuster(cap=39612.0), TieredTieredAccessRequestTemplateAdjuster(bounds=[207.0, 1057.0, 9038.0], rates=[0.82, 0.95, 0.99]), TieredAccessRequestTemplateBatchSizeOffsetAdjuster(weight=1.17), PercentTieredAccessRequestTemplateAdjuster(percent=3.7)],
        trace=[],
        floor=2.8,
        ceiling=4579.2,
    )


@dataclass
class TieredAccessRequestTemplateView:
    """How screens and exports show a tiered access request template."""

    code: str
    name_text: str
    minimum: str
    summary_text: str
    phone: str
    floor_value: str
    reviewer: str
    batch_size: str
    status_label: str


def to_tiered_access_request_template_view(item: TieredAccessRequestTemplate) -> TieredAccessRequestTemplateView:
    return TieredAccessRequestTemplateView(
        code=item.code,
        name_text=item.name,
        minimum=format(item.minimum, ".2f"),
        summary_text=item.summary,
        phone=truncate(item.phone, 64),
        floor_value=format(item.floor_value, ".2f"),
        reviewer=item.reviewer,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_access_request_template_views(
    items: list[TieredAccessRequestTemplate],
) -> list[TieredAccessRequestTemplateView]:
    views: list[TieredAccessRequestTemplateView] = []
    for item in items:
        views.append(to_tiered_access_request_template_view(item))
    return views


def sum_tiered_access_request_template_view(view: TieredAccessRequestTemplateView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_floor_value = float(view.floor_value)
    parsed_batch_size = int(view.batch_size)
    return parsed_minimum + parsed_floor_value + float(parsed_batch_size)


@dataclass
class TieredAccessRequestTemplateReport:
    """Totals of tiered access request templates by name."""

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


def build_tiered_access_request_template_report(
    title: str,
    items: list[TieredAccessRequestTemplate],
    clock: Clock,
) -> TieredAccessRequestTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredAccessRequestTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_access_request_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 227.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 227.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_access_request_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-access-request-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
