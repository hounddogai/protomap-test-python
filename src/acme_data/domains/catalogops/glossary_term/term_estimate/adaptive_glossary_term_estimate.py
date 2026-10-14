"""Adaptive glossary term estimates: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveGlossaryTermEstimateStatus(StrEnum):
    """Where a adaptive glossary term estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveGlossaryTermEstimate:
    """One adaptive glossary term estimate, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    amount: float
    partition: str
    status: AdaptiveGlossaryTermEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermEstimateStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermEstimateStatus.PROPOSED:
                match next_:
                    case AdaptiveGlossaryTermEstimateStatus.APPROVED | AdaptiveGlossaryTermEstimateStatus.REJECTED:
                        return True
                return False
            case AdaptiveGlossaryTermEstimateStatus.APPROVED:
                match next_:
                    case AdaptiveGlossaryTermEstimateStatus.REJECTED:
                        return True
                return False
            case AdaptiveGlossaryTermEstimateStatus.REJECTED:
                match next_:
                    case AdaptiveGlossaryTermEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGlossaryTermEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> AdaptiveGlossaryTermEstimate:
        return AdaptiveGlossaryTermEstimate(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            amount=self.amount,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_glossary_term_estimate(code: str, title: str) -> AdaptiveGlossaryTermEstimate:
    """Starts a adaptive glossary term estimate in status proposed."""
    return AdaptiveGlossaryTermEstimate(
        code=code,
        title=title,
        owner_team="",
        amount=0.0,
        partition="",
        status=AdaptiveGlossaryTermEstimateStatus.PROPOSED,
    )


class AdaptiveGlossaryTermEstimateFactor(Protocol):
    """One step of the adaptive glossary term estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGlossaryTermEstimate, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveGlossaryTermEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveGlossaryTermEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveGlossaryTermEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveGlossaryTermEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamAdaptiveGlossaryTermEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveGlossaryTermEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveGlossaryTermEstimateAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: AdaptiveGlossaryTermEstimate, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class AdaptiveGlossaryTermEstimateEngine:
    """Runs the adaptive glossary term estimate steps in order and keeps a trace of each."""

    steps: list[AdaptiveGlossaryTermEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveGlossaryTermEstimate) -> float:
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

    def evaluate_all(self, items: list[AdaptiveGlossaryTermEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_glossary_term_estimate_engine(flags: Registry) -> AdaptiveGlossaryTermEstimateEngine:
    return AdaptiveGlossaryTermEstimateEngine(
        steps=[FlaggedAdaptiveGlossaryTermEstimateAdjuster(flags=flags, flag="adaptive-glossary-term-estimate-strict", percent=-4.8), PercentAdaptiveGlossaryTermEstimateAdjuster(percent=-18.2), OwnerTeamAdaptiveGlossaryTermEstimateAdjuster(factors={"west": 0.75}), AdaptiveGlossaryTermEstimateAmountOffsetAdjuster(weight=1.62)],
        trace=[],
        floor=3.5,
        ceiling=15743.5,
    )


@dataclass
class AdaptiveGlossaryTermEstimateView:
    """How screens and exports show a adaptive glossary term estimate."""

    code: str
    title_text: str
    owner_team: str
    amount: str
    partition_text: str
    status_label: str


def to_adaptive_glossary_term_estimate_view(item: AdaptiveGlossaryTermEstimate) -> AdaptiveGlossaryTermEstimateView:
    return AdaptiveGlossaryTermEstimateView(
        code=item.code,
        title_text=item.title,
        owner_team=truncate(item.owner_team, 120),
        amount=format(item.amount, ".2f"),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_glossary_term_estimate_views(
    items: list[AdaptiveGlossaryTermEstimate],
) -> list[AdaptiveGlossaryTermEstimateView]:
    views: list[AdaptiveGlossaryTermEstimateView] = []
    for item in items:
        views.append(to_adaptive_glossary_term_estimate_view(item))
    return views


def sum_adaptive_glossary_term_estimate_view(view: AdaptiveGlossaryTermEstimateView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class AdaptiveGlossaryTermEstimateReport:
    """Totals of adaptive glossary term estimates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_glossary_term_estimate_report(
    title: str,
    items: list[AdaptiveGlossaryTermEstimate],
    clock: Clock,
) -> AdaptiveGlossaryTermEstimateReport:
    groups: dict[str, list[AdaptiveGlossaryTermEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveGlossaryTermEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveGlossaryTermEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_adaptive_glossary_term_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-glossary-term-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_glossary_term_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12734.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12734.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_glossary_term_estimate_code(code: str) -> str:
    """Puts a adaptive glossary term estimate code in its canonical AGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGTE-"):
        return clean
    return f"AGTE-{clean.replace(' ', '-')}"
