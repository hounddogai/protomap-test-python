"""Weighted expectation agreements: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExpectationAgreementStatus(StrEnum):
    """Where a weighted expectation agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedExpectationAgreement:
    """A weighted expectation agreement. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    starts_at: int
    retries: int
    visible: bool
    archived: bool
    checksum: str
    priority: int
    unit: str
    status: WeightedExpectationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExpectationAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedExpectationAgreementStatus) -> bool:
        match self.status:
            case WeightedExpectationAgreementStatus.IDLE:
                match next_:
                    case WeightedExpectationAgreementStatus.DRAINING:
                        return True
                return False
            case WeightedExpectationAgreementStatus.WARMING:
                return next_ == WeightedExpectationAgreementStatus.DRAINING
            case WeightedExpectationAgreementStatus.READY:
                return next_ == WeightedExpectationAgreementStatus.DRAINING or next_ == WeightedExpectationAgreementStatus.STOPPED
            case WeightedExpectationAgreementStatus.DRAINING:
                return next_ == WeightedExpectationAgreementStatus.STOPPED
        return False

    def move_to(self, next_: WeightedExpectationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted expectation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.starts_at) - float(self.retries), 2)

    def copy(self) -> WeightedExpectationAgreement:
        return WeightedExpectationAgreement(
            code=self.code,
            title=self.title,
            currency=self.currency,
            starts_at=self.starts_at,
            retries=self.retries,
            visible=self.visible,
            archived=self.archived,
            checksum=self.checksum,
            priority=self.priority,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_expectation_agreement(code: str, title: str) -> WeightedExpectationAgreement:
    """Starts a weighted expectation agreement in status idle."""
    return WeightedExpectationAgreement(
        code=code,
        title=title,
        currency="",
        starts_at=0,
        retries=0,
        visible=False,
        archived=False,
        checksum="",
        priority=0,
        unit="",
        status=WeightedExpectationAgreementStatus.IDLE,
    )


class WeightedExpectationAgreementRule(Protocol):
    """A rule a weighted expectation agreement must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExpectationAgreement) -> list[str]: ...


@dataclass
class WeightedExpectationAgreementCurrencyLengthRule:
    max_length: int

    def check(self, item: WeightedExpectationAgreement) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExpectationAgreementRequiredTitleRule:
    message: str

    def check(self, item: WeightedExpectationAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExpectationAgreementRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExpectationAgreement) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedExpectationAgreementRequiredCodeRule:
    message: str

    def check(self, item: WeightedExpectationAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExpectationAgreementCodePrefixRule:
    prefix: str

    def check(self, item: WeightedExpectationAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedExpectationAgreementCodeLengthRule:
    max_length: int

    def check(self, item: WeightedExpectationAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExpectationAgreementValidator:
    """Runs every rule of a weighted expectation agreement."""

    rules: list[WeightedExpectationAgreementRule]

    def validate(self, item: WeightedExpectationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedExpectationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExpectationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_expectation_agreement_validator() -> WeightedExpectationAgreementValidator:
    return WeightedExpectationAgreementValidator(
        rules=[WeightedExpectationAgreementCurrencyLengthRule(max_length=16), WeightedExpectationAgreementRequiredTitleRule(message="weighted expectation agreement needs this field"), WeightedExpectationAgreementRetriesRangeRule(min=16, max=80), WeightedExpectationAgreementRequiredCodeRule(message="weighted expectation agreement needs this field"), WeightedExpectationAgreementCodePrefixRule(prefix="REF"), WeightedExpectationAgreementCodeLengthRule(max_length=120)],
    )


class WeightedExpectationAgreementStep(Protocol):
    """One step of the weighted expectation agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExpectationAgreement, value: float) -> float: ...


@dataclass
class UnitWeightedExpectationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedExpectationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedExpectationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExpectationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedExpectationAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExpectationAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedExpectationAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExpectationAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedExpectationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExpectationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExpectationAgreementEngine:
    """Runs the weighted expectation agreement steps in order and keeps a trace of each."""

    steps: list[WeightedExpectationAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedExpectationAgreement) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[WeightedExpectationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_expectation_agreement_engine(flags: Registry) -> WeightedExpectationAgreementEngine:
    return WeightedExpectationAgreementEngine(
        steps=[UnitWeightedExpectationAgreementAdjuster(factors={"online": 0.76, "east": 1.33}), PercentWeightedExpectationAgreementAdjuster(percent=20.0), RoundingWeightedExpectationAgreementAdjuster(step=0.05), MinimumWeightedExpectationAgreementAdjuster(minimum=29.7), FlaggedWeightedExpectationAgreementAdjuster(flags=flags, flag="weighted-expectation-agreement-capped", percent=7.1)],
        trace=[],
        floor=3.2,
        ceiling=37733.5,
    )


@dataclass
class WeightedExpectationAgreementView:
    """How screens and exports show a weighted expectation agreement."""

    code: str
    title_text: str
    currency_text: str
    starts_at: str
    retries: str
    visible: str
    archived: str
    checksum_text: str
    priority: str
    unit: str
    status_label: str


def to_weighted_expectation_agreement_view(item: WeightedExpectationAgreement) -> WeightedExpectationAgreementView:
    return WeightedExpectationAgreementView(
        code=item.code,
        title_text=truncate(item.title, 80),
        currency_text=truncate(item.currency, 64),
        starts_at=str(item.starts_at),
        retries=str(item.retries),
        visible=f"{item.visible}",
        archived=f"{item.archived}",
        checksum_text=item.checksum,
        priority=str(item.priority),
        unit=truncate(item.unit, 40),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_expectation_agreement_views(
    items: list[WeightedExpectationAgreement],
) -> list[WeightedExpectationAgreementView]:
    views: list[WeightedExpectationAgreementView] = []
    for item in items:
        views.append(to_weighted_expectation_agreement_view(item))
    return views


def sum_weighted_expectation_agreement_view(view: WeightedExpectationAgreementView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_retries = int(view.retries)
    parsed_priority = int(view.priority)
    return float(parsed_starts_at) + float(parsed_retries) + float(parsed_priority)


@dataclass
class WeightedExpectationAgreementReport:
    """Totals of weighted expectation agreements by unit."""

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


def build_weighted_expectation_agreement_report(
    title: str,
    items: list[WeightedExpectationAgreement],
    clock: Clock,
) -> WeightedExpectationAgreementReport:
    groups: dict[str, list[WeightedExpectationAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedExpectationAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return WeightedExpectationAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_expectation_agreement_code(code: str) -> str:
    """Puts a weighted expectation agreement code in its canonical WEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEA-"):
        return clean
    return f"WEA-{clean.replace(' ', '-')}"


def weighted_expectation_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84754.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84754.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_expectation_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_expectation_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
