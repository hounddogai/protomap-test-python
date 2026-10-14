"""Weighted steward plans: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedStewardPlanStatus(StrEnum):
    """Where a weighted steward plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedStewardPlan:
    """A weighted steward plan as the steward team keeps it."""

    code: str
    label: str
    watermark: int
    quantity: int
    maximum: float
    title: str
    duration_minutes: int
    rate: float
    minimum: float
    bytes_scanned: int
    status: WeightedStewardPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedStewardPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedStewardPlanStatus) -> bool:
        match self.status:
            case WeightedStewardPlanStatus.REQUESTED:
                return next_ == WeightedStewardPlanStatus.EXPIRED
            case WeightedStewardPlanStatus.GRANTED:
                match next_:
                    case WeightedStewardPlanStatus.REVOKED | WeightedStewardPlanStatus.EXPIRED:
                        return True
                return False
            case WeightedStewardPlanStatus.REVOKED:
                return next_ == WeightedStewardPlanStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedStewardPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted steward plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.rate + self.minimum, 2)

    def copy(self) -> WeightedStewardPlan:
        return WeightedStewardPlan(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            quantity=self.quantity,
            maximum=self.maximum,
            title=self.title,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            minimum=self.minimum,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_steward_plan(code: str, label: str) -> WeightedStewardPlan:
    """Starts a weighted steward plan in status requested."""
    return WeightedStewardPlan(
        code=code,
        label=label,
        watermark=0,
        quantity=0,
        maximum=0.0,
        title="",
        duration_minutes=0,
        rate=0.0,
        minimum=0.0,
        bytes_scanned=0,
        status=WeightedStewardPlanStatus.REQUESTED,
    )


class WeightedStewardPlanRule(Protocol):
    """A rule a weighted steward plan must pass. Check returns its problems, or none."""

    def check(self, item: WeightedStewardPlan) -> list[str]: ...


@dataclass
class WeightedStewardPlanRequiredTitleRule:
    message: str

    def check(self, item: WeightedStewardPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedStewardPlanWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: WeightedStewardPlan) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class WeightedStewardPlanLabelLengthRule:
    max_length: int

    def check(self, item: WeightedStewardPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedStewardPlanCodePrefixRule:
    prefix: str

    def check(self, item: WeightedStewardPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedStewardPlanValidator:
    """Runs every rule of a weighted steward plan."""

    rules: list[WeightedStewardPlanRule]

    def validate(self, item: WeightedStewardPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedStewardPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedStewardPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_steward_plan_validator() -> WeightedStewardPlanValidator:
    return WeightedStewardPlanValidator(
        rules=[WeightedStewardPlanRequiredTitleRule(message="weighted steward plan needs a value"), WeightedStewardPlanWatermarkRangeRule(min=32, max=120), WeightedStewardPlanLabelLengthRule(max_length=120), WeightedStewardPlanCodePrefixRule(prefix="X")],
    )


class WeightedStewardPlanAdjuster(Protocol):
    """One step of the weighted steward plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedStewardPlan, value: float) -> float: ...


@dataclass
class PercentWeightedStewardPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedStewardPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedStewardPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedStewardPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWeightedStewardPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedStewardPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedStewardPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedStewardPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedStewardPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedStewardPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedStewardPlanEngine:
    """Runs the weighted steward plan steps in order and keeps a trace of each."""

    steps: list[WeightedStewardPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedStewardPlan) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[WeightedStewardPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_steward_plan_engine(flags: Registry) -> WeightedStewardPlanEngine:
    return WeightedStewardPlanEngine(
        steps=[PercentWeightedStewardPlanAdjuster(percent=-6.4), CapWeightedStewardPlanAdjuster(cap=35682.0), TieredWeightedStewardPlanAdjuster(bounds=[442.0, 2715.0], rates=[0.99, 1.05]), FlaggedWeightedStewardPlanAdjuster(flags=flags, flag="weighted-steward-plan-manual", percent=0.5), RoundingWeightedStewardPlanAdjuster(step=1.0)],
        trace=[],
        floor=4.8,
        ceiling=89876.6,
    )


@dataclass
class WeightedStewardPlanView:
    """How screens and exports show a weighted steward plan."""

    code: str
    label_text: str
    watermark_text: str
    quantity: str
    maximum_text: str
    title: str
    duration_minutes: str
    rate_text: str
    minimum: str
    bytes_scanned_text: str
    status_label: str


def to_weighted_steward_plan_view(item: WeightedStewardPlan) -> WeightedStewardPlanView:
    return WeightedStewardPlanView(
        code=item.code,
        label_text=item.label,
        watermark_text=str(item.watermark),
        quantity=str(item.quantity),
        maximum_text=format(item.maximum, ".2f"),
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        rate_text=format(item.rate, ".2f"),
        minimum=format(item.minimum, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_steward_plan_views(items: list[WeightedStewardPlan]) -> list[WeightedStewardPlanView]:
    views: list[WeightedStewardPlanView] = []
    for item in items:
        views.append(to_weighted_steward_plan_view(item))
    return views


def sum_weighted_steward_plan_view(view: WeightedStewardPlanView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_quantity = int(view.quantity)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_watermark) + float(parsed_quantity) + parsed_maximum


@dataclass
class WeightedStewardPlanReport:
    """Totals of weighted steward plans by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_steward_plan_report(
    title: str,
    items: list[WeightedStewardPlan],
    clock: Clock,
) -> WeightedStewardPlanReport:
    groups: dict[str, list[WeightedStewardPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedStewardPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return WeightedStewardPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_steward_plan(score: float) -> str:
    """Names the band a weighted steward plan score falls in."""
    if score < 5.0:
        return "low"
    if score < 26.3:
        return "elevated"
    if score < 44.6:
        return "high"
    return "ok"


def merge_weighted_steward_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_steward_plan_code(code: str) -> str:
    """Puts a weighted steward plan code in its canonical WSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSP-"):
        return clean
    return f"WSP-{clean.replace(' ', '-')}"


def weighted_steward_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94625.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94625.0:
            break
        spent += amount
        accepted += 1
    return accepted
