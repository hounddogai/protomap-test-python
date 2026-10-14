"""Default parameter agreements: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.review.primary_export_template import (
    PrimaryExportTemplate,
    primary_export_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultParameterAgreementStatus(StrEnum):
    """Where a default parameter agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultParameterAgreement:
    """The record of a default parameter agreement and its current status."""

    code: str
    name: str
    sample_rate: float
    currency: str
    owner_id: str
    title: str
    null_ratio: float
    external_ref: str
    status: DefaultParameterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultParameterAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultParameterAgreementStatus) -> bool:
        match self.status:
            case DefaultParameterAgreementStatus.OPEN:
                match next_:
                    case DefaultParameterAgreementStatus.IN_REVIEW:
                        return True
                return False
            case DefaultParameterAgreementStatus.IN_REVIEW:
                match next_:
                    case DefaultParameterAgreementStatus.RESOLVED:
                        return True
                return False
            case DefaultParameterAgreementStatus.RESOLVED:
                return next_ == DefaultParameterAgreementStatus.ARCHIVED
            case DefaultParameterAgreementStatus.REOPENED:
                match next_:
                    case DefaultParameterAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultParameterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default parameter agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.sample_rate * self.null_ratio, 2)

    def copy(self) -> DefaultParameterAgreement:
        return DefaultParameterAgreement(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            currency=self.currency,
            owner_id=self.owner_id,
            title=self.title,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_parameter_agreement(code: str, name: str) -> DefaultParameterAgreement:
    """Starts a default parameter agreement in status open."""
    return DefaultParameterAgreement(
        code=code,
        name=name,
        sample_rate=0.0,
        currency="",
        owner_id="",
        title="",
        null_ratio=0.0,
        external_ref="",
        status=DefaultParameterAgreementStatus.OPEN,
    )


class DefaultParameterAgreementRule(Protocol):
    """A rule a default parameter agreement must pass. Check returns its problems, or none."""

    def check(self, item: DefaultParameterAgreement) -> list[str]: ...


@dataclass
class DefaultParameterAgreementCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultParameterAgreement) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterAgreementRequiredCodeRule:
    message: str

    def check(self, item: DefaultParameterAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterAgreementCodePrefixRule:
    prefix: str

    def check(self, item: DefaultParameterAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultParameterAgreementCodeLengthRule:
    max_length: int

    def check(self, item: DefaultParameterAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterAgreementRequiredNameRule:
    message: str

    def check(self, item: DefaultParameterAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterAgreementValidator:
    """Runs every rule of a default parameter agreement."""

    rules: list[DefaultParameterAgreementRule]

    def validate(self, item: DefaultParameterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultParameterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultParameterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_parameter_agreement_validator() -> DefaultParameterAgreementValidator:
    return DefaultParameterAgreementValidator(
        rules=[DefaultParameterAgreementCurrencyLengthRule(max_length=255), DefaultParameterAgreementRequiredCodeRule(message="default parameter agreement needs an entry"), DefaultParameterAgreementCodePrefixRule(prefix="X"), DefaultParameterAgreementCodeLengthRule(max_length=86400), DefaultParameterAgreementRequiredNameRule(message="default parameter agreement needs a value")],
    )


class DefaultParameterAgreementModifier(Protocol):
    """One step of the default parameter agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float: ...


@dataclass
class CapDefaultParameterAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultParameterAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultParameterAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultParameterAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultParameterAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultParameterAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultParameterAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultParameterAgreementEngine:
    """Runs the default parameter agreement steps in order and keeps a trace of each."""

    steps: list[DefaultParameterAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultParameterAgreement) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultParameterAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_parameter_agreement_engine(flags: Registry) -> DefaultParameterAgreementEngine:
    return DefaultParameterAgreementEngine(
        steps=[CapDefaultParameterAgreementAdjuster(cap=41909.0), MinimumDefaultParameterAgreementAdjuster(minimum=3.1), PercentDefaultParameterAgreementAdjuster(percent=-1.6), FlaggedDefaultParameterAgreementAdjuster(flags=flags, flag="default-parameter-agreement-tiered", percent=2.5), RoundingDefaultParameterAgreementAdjuster(step=5.0), TieredDefaultParameterAgreementAdjuster(bounds=[1143.0, 9805.0], rates=[1.07, 0.81])],
        trace=[],
        floor=2.2,
        ceiling=95019.0,
    )


@dataclass
class DefaultParameterAgreementReport:
    """Totals of default parameter agreements by name."""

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


def build_default_parameter_agreement_report(
    title: str,
    items: list[DefaultParameterAgreement],
    clock: Clock,
) -> DefaultParameterAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultParameterAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_parameter_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def default_parameter_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30711.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_parameter_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_parameter_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_primary_export_templates_for_agreement(items: list[PrimaryExportTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_default_parameter_agreements_from_template(
    items: list[PrimaryExportTemplate],
) -> list[DefaultParameterAgreement]:
    out: list[DefaultParameterAgreement] = []
    for item in items:
        derived = new_default_parameter_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_default_parameter_agreement(item: DefaultParameterAgreement) -> str:
    return primary_export_template_bucket(item.effective_exposure())
