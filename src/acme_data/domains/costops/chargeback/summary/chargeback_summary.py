"""Chargeback summaries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ChargebackSummaryStatus(StrEnum):
    """Where a chargeback summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ChargebackSummary:
    """A chargeback summary as the chargeback team keeps it."""

    code: str
    label: str
    phone: str
    archived: bool
    quantity: int
    partition: str
    weight: float
    status: ChargebackSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ChargebackSummaryStatus) -> bool:
        match self.status:
            case ChargebackSummaryStatus.IDLE:
                match next_:
                    case ChargebackSummaryStatus.READY:
                        return True
                return False
            case ChargebackSummaryStatus.WARMING:
                return next_ == ChargebackSummaryStatus.STOPPED
            case ChargebackSummaryStatus.READY:
                return next_ == ChargebackSummaryStatus.DRAINING or next_ == ChargebackSummaryStatus.STOPPED
            case ChargebackSummaryStatus.DRAINING:
                match next_:
                    case ChargebackSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'chargeback summary'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.quantity) + self.weight, 2)

    def copy(self) -> ChargebackSummary:
        return ChargebackSummary(
            code=self.code,
            label=self.label,
            phone=self.phone,
            archived=self.archived,
            quantity=self.quantity,
            partition=self.partition,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_summary(code: str, label: str) -> ChargebackSummary:
    """Starts a chargeback summary in status idle."""
    return ChargebackSummary(
        code=code,
        label=label,
        phone="",
        archived=False,
        quantity=0,
        partition="",
        weight=0.0,
        status=ChargebackSummaryStatus.IDLE,
    )


class ChargebackSummaryRule(Protocol):
    """A rule a chargeback summary must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackSummary) -> list[str]: ...


@dataclass
class ChargebackSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackSummaryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackSummary) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackSummaryLabelLengthRule:
    max_length: int

    def check(self, item: ChargebackSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackSummaryAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ChargebackSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is not allowed"]
        return []


@dataclass
class ChargebackSummaryRequiredCodeRule:
    message: str

    def check(self, item: ChargebackSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackSummaryArchivedGuardRule:
    limit: int

    def check(self, item: ChargebackSummary) -> list[str]:
        if item.archived and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while archived"]
        return []


@dataclass
class ChargebackSummaryValidator:
    """Runs every rule of a chargeback summary."""

    rules: list[ChargebackSummaryRule]

    def validate(self, item: ChargebackSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_summary_validator() -> ChargebackSummaryValidator:
    return ChargebackSummaryValidator(
        rules=[ChargebackSummaryCodePrefixRule(prefix="X"), ChargebackSummaryQuantityRangeRule(min=120, max=255), ChargebackSummaryLabelLengthRule(max_length=16), ChargebackSummaryAllowedPartitionRule(allowed=[]), ChargebackSummaryRequiredCodeRule(message="chargeback summary needs this field"), ChargebackSummaryArchivedGuardRule(limit=120)],
    )


class ChargebackSummaryStep(Protocol):
    """One step of the chargeback summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackSummary, value: float) -> float: ...


@dataclass
class FlaggedChargebackSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingChargebackSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumChargebackSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelChargebackSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredChargebackSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentChargebackSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackSummaryEngine:
    """Runs the chargeback summary steps in order and keeps a trace of each."""

    steps: list[ChargebackSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackSummary) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_summary_engine(flags: Registry) -> ChargebackSummaryEngine:
    return ChargebackSummaryEngine(
        steps=[FlaggedChargebackSummaryAdjuster(flags=flags, flag="chargeback-summary-batched", percent=-3.9), RoundingChargebackSummaryAdjuster(step=0.5), MinimumChargebackSummaryAdjuster(minimum=14.3), LabelChargebackSummaryAdjuster(factors={"retail": 1.2, "north": 1.15, "west": 1.27}), TieredChargebackSummaryAdjuster(bounds=[7050.0, 7597.0, 8086.0, 8588.0], rates=[1.05, 1.04, 0.98, 1.19]), PercentChargebackSummaryAdjuster(percent=-2.7)],
        trace=[],
        floor=4.1,
        ceiling=29172.9,
    )


@dataclass
class ChargebackSummaryView:
    """How screens and exports show a chargeback summary."""

    code: str
    label: str
    phone: str
    archived_text: str
    quantity: str
    partition_text: str
    weight_text: str
    status_label: str


def to_chargeback_summary_view(item: ChargebackSummary) -> ChargebackSummaryView:
    return ChargebackSummaryView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 40),
        phone=truncate(item.phone, 120),
        archived_text=f"{item.archived}",
        quantity=str(item.quantity),
        partition_text=truncate(item.partition, 64),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_summary_views(items: list[ChargebackSummary]) -> list[ChargebackSummaryView]:
    views: list[ChargebackSummaryView] = []
    for item in items:
        views.append(to_chargeback_summary_view(item))
    return views


def sum_chargeback_summary_view(view: ChargebackSummaryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_weight = float(view.weight_text)
    return float(parsed_quantity) + parsed_weight


def classify_chargeback_summary(score: float) -> str:
    """Names the band a chargeback summary score falls in."""
    if score < 81.1:
        return "ok"
    if score < 86.2:
        return "high"
    if score < 99.1:
        return "elevated"
    return "low"


def chargeback_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_chargeback_summary_code(code: str) -> str:
    """Puts a chargeback summary code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"
