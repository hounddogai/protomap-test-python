"""Fallback consumer lag proposals: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackConsumerLagProposalStatus(StrEnum):
    """Where a fallback consumer lag proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackConsumerLagProposal:
    """A fallback consumer lag proposal as the consumer lag team keeps it."""

    code: str
    label: str
    source: str
    description: str
    column: str
    quantity: int
    status: FallbackConsumerLagProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConsumerLagProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackConsumerLagProposalStatus) -> bool:
        match self.status:
            case FallbackConsumerLagProposalStatus.IDLE:
                return next_ == FallbackConsumerLagProposalStatus.DRAINING or next_ == FallbackConsumerLagProposalStatus.STOPPED
            case FallbackConsumerLagProposalStatus.WARMING:
                return next_ == FallbackConsumerLagProposalStatus.DRAINING
            case FallbackConsumerLagProposalStatus.READY:
                return next_ == FallbackConsumerLagProposalStatus.DRAINING
            case FallbackConsumerLagProposalStatus.DRAINING:
                match next_:
                    case FallbackConsumerLagProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackConsumerLagProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback consumer lag proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> FallbackConsumerLagProposal:
        return FallbackConsumerLagProposal(
            code=self.code,
            label=self.label,
            source=self.source,
            description=self.description,
            column=self.column,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_consumer_lag_proposal(code: str, label: str) -> FallbackConsumerLagProposal:
    """Starts a fallback consumer lag proposal in status idle."""
    return FallbackConsumerLagProposal(
        code=code,
        label=label,
        source="",
        description="",
        column="",
        quantity=0,
        status=FallbackConsumerLagProposalStatus.IDLE,
    )


class FallbackConsumerLagProposalRule(Protocol):
    """A rule a fallback consumer lag proposal must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConsumerLagProposal) -> list[str]: ...


@dataclass
class FallbackConsumerLagProposalLabelLengthRule:
    max_length: int

    def check(self, item: FallbackConsumerLagProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsumerLagProposalRequiredDescriptionRule:
    message: str

    def check(self, item: FallbackConsumerLagProposal) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsumerLagProposalSourceLengthRule:
    max_length: int

    def check(self, item: FallbackConsumerLagProposal) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsumerLagProposalRequiredCodeRule:
    message: str

    def check(self, item: FallbackConsumerLagProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsumerLagProposalValidator:
    """Runs every rule of a fallback consumer lag proposal."""

    rules: list[FallbackConsumerLagProposalRule]

    def validate(self, item: FallbackConsumerLagProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConsumerLagProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConsumerLagProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_consumer_lag_proposal_validator() -> FallbackConsumerLagProposalValidator:
    return FallbackConsumerLagProposalValidator(
        rules=[FallbackConsumerLagProposalLabelLengthRule(max_length=3600), FallbackConsumerLagProposalRequiredDescriptionRule(message="fallback consumer lag proposal needs an entry"), FallbackConsumerLagProposalSourceLengthRule(max_length=1000), FallbackConsumerLagProposalRequiredCodeRule(message="fallback consumer lag proposal needs an entry")],
    )


class FallbackConsumerLagProposalFactor(Protocol):
    """One step of the fallback consumer lag proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float: ...


@dataclass
class TieredFallbackConsumerLagProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackConsumerLagProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackConsumerLagProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackConsumerLagProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackConsumerLagProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackConsumerLagProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackConsumerLagProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackConsumerLagProposalEngine:
    """Runs the fallback consumer lag proposal steps in order and keeps a trace of each."""

    steps: list[FallbackConsumerLagProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackConsumerLagProposal) -> float:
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

    def evaluate_all(self, items: list[FallbackConsumerLagProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_consumer_lag_proposal_engine(flags: Registry) -> FallbackConsumerLagProposalEngine:
    return FallbackConsumerLagProposalEngine(
        steps=[TieredFallbackConsumerLagProposalAdjuster(bounds=[835.0, 5301.0, 5639.0], rates=[0.89, 1.09, 1.1]), FlaggedFallbackConsumerLagProposalAdjuster(flags=flags, flag="fallback-consumer-lag-proposal-regional", percent=6.9), CapFallbackConsumerLagProposalAdjuster(cap=44956.0), RoundingFallbackConsumerLagProposalAdjuster(step=5.0), PercentFallbackConsumerLagProposalAdjuster(percent=8.8), MinimumFallbackConsumerLagProposalAdjuster(minimum=48.1)],
        trace=[],
        floor=4.7,
        ceiling=20051.2,
    )


@dataclass
class FallbackConsumerLagProposalView:
    """How screens and exports show a fallback consumer lag proposal."""

    code_text: str
    label_text: str
    source: str
    description: str
    column: str
    quantity_text: str
    status_label: str


def to_fallback_consumer_lag_proposal_view(item: FallbackConsumerLagProposal) -> FallbackConsumerLagProposalView:
    return FallbackConsumerLagProposalView(
        code_text=item.code,
        label_text=item.label,
        source=item.source,
        description=truncate(item.description, 80),
        column=truncate(item.column, 120),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_consumer_lag_proposal_views(
    items: list[FallbackConsumerLagProposal],
) -> list[FallbackConsumerLagProposalView]:
    views: list[FallbackConsumerLagProposalView] = []
    for item in items:
        views.append(to_fallback_consumer_lag_proposal_view(item))
    return views


def sum_fallback_consumer_lag_proposal_view(view: FallbackConsumerLagProposalView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class FallbackConsumerLagProposalReport:
    """Totals of fallback consumer lag proposals by source."""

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


def build_fallback_consumer_lag_proposal_report(
    title: str,
    items: list[FallbackConsumerLagProposal],
    clock: Clock,
) -> FallbackConsumerLagProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackConsumerLagProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_consumer_lag_proposal_code(code: str) -> str:
    """Puts a fallback consumer lag proposal code in its canonical FCLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCLP-"):
        return clean
    return f"FCLP-{clean.replace(' ', '-')}"


def fallback_consumer_lag_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
