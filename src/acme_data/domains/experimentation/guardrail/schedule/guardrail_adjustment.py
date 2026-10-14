"""Guardrail adjustments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailAdjustmentStatus(StrEnum):
    """Where a guardrail adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GuardrailAdjustment:
    """A guardrail adjustment as the guardrail team keeps it."""

    code: str
    title: str
    revision: int
    external_ref: str
    batch_size: int
    minimum: float
    amount: float
    unit: str
    job_id: str
    maximum: float
    status: GuardrailAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GuardrailAdjustmentStatus) -> bool:
        match self.status:
            case GuardrailAdjustmentStatus.PROPOSED:
                return next_ == GuardrailAdjustmentStatus.APPROVED or next_ == GuardrailAdjustmentStatus.REJECTED
            case GuardrailAdjustmentStatus.APPROVED:
                return next_ == GuardrailAdjustmentStatus.WITHDRAWN
            case GuardrailAdjustmentStatus.REJECTED:
                return next_ == GuardrailAdjustmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: GuardrailAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'guardrail adjustment'} {self.code}"

    def net_value(self) -> float:
        return round(self.minimum + self.amount, 2)

    def copy(self) -> GuardrailAdjustment:
        return GuardrailAdjustment(
            code=self.code,
            title=self.title,
            revision=self.revision,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            minimum=self.minimum,
            amount=self.amount,
            unit=self.unit,
            job_id=self.job_id,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_guardrail_adjustment(code: str, title: str) -> GuardrailAdjustment:
    """Starts a guardrail adjustment in status proposed."""
    return GuardrailAdjustment(
        code=code,
        title=title,
        revision=0,
        external_ref="",
        batch_size=0,
        minimum=0.0,
        amount=0.0,
        unit="",
        job_id="",
        maximum=0.0,
        status=GuardrailAdjustmentStatus.PROPOSED,
    )


class GuardrailAdjustmentRule(Protocol):
    """A rule a guardrail adjustment must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailAdjustment) -> list[str]: ...


@dataclass
class GuardrailAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: GuardrailAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailAdjustmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailAdjustment) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class GuardrailAdjustmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailAdjustment) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailAdjustmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailAdjustment) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailAdjustmentValidator:
    """Runs every rule of a guardrail adjustment."""

    rules: list[GuardrailAdjustmentRule]

    def validate(self, item: GuardrailAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_adjustment_validator() -> GuardrailAdjustmentValidator:
    return GuardrailAdjustmentValidator(
        rules=[GuardrailAdjustmentRequiredTitleRule(message="guardrail adjustment needs a value"), GuardrailAdjustmentCodePrefixRule(prefix="REF"), GuardrailAdjustmentBatchSizeRangeRule(min=64, max=3600), GuardrailAdjustmentMinimumRangeRule(min=0.5, max=313.2), GuardrailAdjustmentAmountRangeRule(min=9.7, max=2184.7), GuardrailAdjustmentCodeLengthRule(max_length=120)],
    )


class GuardrailAdjustmentFactor(Protocol):
    """One step of the guardrail adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailAdjustment, value: float) -> float: ...


@dataclass
class UnitGuardrailAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: GuardrailAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGuardrailAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGuardrailAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGuardrailAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailAdjustmentEngine:
    """Runs the guardrail adjustment steps in order and keeps a trace of each."""

    steps: list[GuardrailAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GuardrailAdjustment) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[GuardrailAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_guardrail_adjustment_engine() -> GuardrailAdjustmentEngine:
    return GuardrailAdjustmentEngine(
        steps=[UnitGuardrailAdjustmentAdjuster(factors={"east": 0.91, "south": 0.79}), RoundingGuardrailAdjustmentAdjuster(step=1.0), TieredGuardrailAdjustmentAdjuster(bounds=[2664.0, 3217.0, 3230.0, 4437.0], rates=[1.06, 1.05, 0.99, 0.96]), PercentGuardrailAdjustmentAdjuster(percent=17.1)],
        trace=[],
        floor=2.7,
        ceiling=85619.3,
    )


@dataclass
class GuardrailAdjustmentView:
    """How screens and exports show a guardrail adjustment."""

    code: str
    title: str
    revision_text: str
    external_ref: str
    batch_size: str
    minimum: str
    amount: str
    unit_text: str
    job_id: str
    maximum: str
    status_label: str


def to_guardrail_adjustment_view(item: GuardrailAdjustment) -> GuardrailAdjustmentView:
    return GuardrailAdjustmentView(
        code=item.code,
        title=truncate(item.title, 64),
        revision_text=str(item.revision),
        external_ref=item.external_ref,
        batch_size=str(item.batch_size),
        minimum=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        unit_text=truncate(item.unit, 40),
        job_id=item.job_id,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_adjustment_views(items: list[GuardrailAdjustment]) -> list[GuardrailAdjustmentView]:
    views: list[GuardrailAdjustmentView] = []
    for item in items:
        views.append(to_guardrail_adjustment_view(item))
    return views


def sum_guardrail_adjustment_view(view: GuardrailAdjustmentView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_batch_size = int(view.batch_size)
    parsed_minimum = float(view.minimum)
    return float(parsed_revision) + float(parsed_batch_size) + parsed_minimum


@dataclass
class GuardrailAdjustmentReport:
    """Totals of guardrail adjustments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_guardrail_adjustment_report(
    title: str,
    items: list[GuardrailAdjustment],
    clock: Clock,
) -> GuardrailAdjustmentReport:
    groups: dict[str, list[GuardrailAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return GuardrailAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_guardrail_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_guardrail_adjustment_code(code: str) -> str:
    """Puts a guardrail adjustment code in its canonical GA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GA-"):
        return clean
    return f"GA-{clean.replace(' ', '-')}"


def classify_guardrail_adjustment(score: float) -> str:
    """Names the band a guardrail adjustment score falls in."""
    if score < 4.8:
        return "high"
    if score < 46.9:
        return "critical"
    if score < 59.8:
        return "minimal"
    return "low"
