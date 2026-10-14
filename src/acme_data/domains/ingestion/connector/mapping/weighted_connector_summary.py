"""Weighted connector summaries: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.allocation.cursor_rollup import cursor_rollup_weight
from acme_data.domains.ingestion.cursor.allocation.default_cursor_template import DefaultCursorTemplate
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedConnectorSummaryStatus(StrEnum):
    """Where a weighted connector summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedConnectorSummary:
    """One weighted connector summary, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    quantity: int
    limit: int
    weight: float
    job_id: str
    status: WeightedConnectorSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConnectorSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedConnectorSummaryStatus) -> bool:
        match self.status:
            case WeightedConnectorSummaryStatus.IDLE:
                return next_ == WeightedConnectorSummaryStatus.WARMING or next_ == WeightedConnectorSummaryStatus.STOPPED
            case WeightedConnectorSummaryStatus.WARMING:
                return next_ == WeightedConnectorSummaryStatus.READY
            case WeightedConnectorSummaryStatus.READY:
                return next_ == WeightedConnectorSummaryStatus.DRAINING or next_ == WeightedConnectorSummaryStatus.STOPPED
            case WeightedConnectorSummaryStatus.DRAINING:
                match next_:
                    case WeightedConnectorSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedConnectorSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted connector summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted connector summary'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.quantity) + float(self.limit), 2)

    def copy(self) -> WeightedConnectorSummary:
        return WeightedConnectorSummary(
            code=self.code,
            name=self.name,
            country=self.country,
            quantity=self.quantity,
            limit=self.limit,
            weight=self.weight,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_connector_summary(code: str, name: str) -> WeightedConnectorSummary:
    """Starts a weighted connector summary in status idle."""
    return WeightedConnectorSummary(
        code=code,
        name=name,
        country="",
        quantity=0,
        limit=0,
        weight=0.0,
        job_id="",
        status=WeightedConnectorSummaryStatus.IDLE,
    )


class WeightedConnectorSummaryRule(Protocol):
    """A rule a weighted connector summary must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConnectorSummary) -> list[str]: ...


@dataclass
class WeightedConnectorSummaryCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConnectorSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConnectorSummaryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConnectorSummary) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConnectorSummaryRequiredCountryRule:
    message: str

    def check(self, item: WeightedConnectorSummary) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorSummaryRequiredJobIdRule:
    message: str

    def check(self, item: WeightedConnectorSummary) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorSummaryRequiredNameRule:
    message: str

    def check(self, item: WeightedConnectorSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorSummaryValidator:
    """Runs every rule of a weighted connector summary."""

    rules: list[WeightedConnectorSummaryRule]

    def validate(self, item: WeightedConnectorSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConnectorSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConnectorSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_connector_summary_validator() -> WeightedConnectorSummaryValidator:
    return WeightedConnectorSummaryValidator(
        rules=[WeightedConnectorSummaryCodeLengthRule(max_length=120), WeightedConnectorSummaryQuantityRangeRule(min=64, max=3600), WeightedConnectorSummaryRequiredCountryRule(message="weighted connector summary needs a value"), WeightedConnectorSummaryRequiredJobIdRule(message="weighted connector summary needs this field"), WeightedConnectorSummaryRequiredNameRule(message="weighted connector summary needs an entry")],
    )


class WeightedConnectorSummaryFactor(Protocol):
    """One step of the weighted connector summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConnectorSummary, value: float) -> float: ...


@dataclass
class FlaggedWeightedConnectorSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConnectorSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedConnectorSummaryLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: WeightedConnectorSummary, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredWeightedConnectorSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedConnectorSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedConnectorSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedConnectorSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedConnectorSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConnectorSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedConnectorSummaryEngine:
    """Runs the weighted connector summary steps in order and keeps a trace of each."""

    steps: list[WeightedConnectorSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedConnectorSummary) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedConnectorSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_connector_summary_engine(flags: Registry) -> WeightedConnectorSummaryEngine:
    return WeightedConnectorSummaryEngine(
        steps=[FlaggedWeightedConnectorSummaryAdjuster(flags=flags, flag="weighted-connector-summary-batched", percent=-6.0), WeightedConnectorSummaryLimitOffsetAdjuster(weight=1.59), TieredWeightedConnectorSummaryAdjuster(bounds=[5502.0, 7193.0, 7748.0], rates=[0.82, 1.05, 1.06]), CapWeightedConnectorSummaryAdjuster(cap=8660.0), RoundingWeightedConnectorSummaryAdjuster(step=0.05)],
        trace=[],
        floor=3.9,
        ceiling=49335.7,
    )


@dataclass
class WeightedConnectorSummaryView:
    """How screens and exports show a weighted connector summary."""

    code: str
    name: str
    country_text: str
    quantity: str
    limit: str
    weight: str
    job_id_text: str
    status_label: str


def to_weighted_connector_summary_view(item: WeightedConnectorSummary) -> WeightedConnectorSummaryView:
    return WeightedConnectorSummaryView(
        code=item.code,
        name=item.name,
        country_text=item.country,
        quantity=str(item.quantity),
        limit=str(item.limit),
        weight=format(item.weight, ".2f"),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_connector_summary_views(
    items: list[WeightedConnectorSummary],
) -> list[WeightedConnectorSummaryView]:
    views: list[WeightedConnectorSummaryView] = []
    for item in items:
        views.append(to_weighted_connector_summary_view(item))
    return views


def sum_weighted_connector_summary_view(view: WeightedConnectorSummaryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_limit = int(view.limit)
    parsed_weight = float(view.weight)
    return float(parsed_quantity) + float(parsed_limit) + parsed_weight


def normalize_weighted_connector_summary_code(code: str) -> str:
    """Puts a weighted connector summary code in its canonical WCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCS-"):
        return clean
    return f"WCS-{clean.replace(' ', '-')}"


def weighted_connector_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def weighted_connector_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37357.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37357.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_connector_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_cursor_templates_for_summary(items: list[DefaultCursorTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_weighted_connector_summaries_from_template(
    items: list[DefaultCursorTemplate],
) -> list[WeightedConnectorSummary]:
    out: list[WeightedConnectorSummary] = []
    for item in items:
        derived = new_weighted_connector_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_weighted_connector_summary(item: WeightedConnectorSummary) -> float:
    return cursor_rollup_weight(6, True)
