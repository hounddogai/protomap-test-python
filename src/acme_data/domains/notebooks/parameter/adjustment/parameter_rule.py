"""Parameter rules: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterRuleStatus(StrEnum):
    """Where a parameter rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ParameterRule:
    """The record of a parameter rule and its current status."""

    code: str
    title: str
    quantity: int
    bytes_scanned: int
    sample_rate: float
    retries: int
    partition: str
    label: str
    score: float
    phone: str
    status: ParameterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ParameterRuleStatus) -> bool:
        match self.status:
            case ParameterRuleStatus.PLANNED:
                return next_ == ParameterRuleStatus.CANCELLED
            case ParameterRuleStatus.SCHEDULED:
                return next_ == ParameterRuleStatus.IN_PROGRESS
            case ParameterRuleStatus.IN_PROGRESS:
                match next_:
                    case ParameterRuleStatus.COMPLETED | ParameterRuleStatus.CANCELLED:
                        return True
                return False
            case ParameterRuleStatus.COMPLETED:
                return next_ == ParameterRuleStatus.CANCELLED
        return False

    def move_to(self, next_: ParameterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'parameter rule'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.sample_rate, 2)

    def copy(self) -> ParameterRule:
        return ParameterRule(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            retries=self.retries,
            partition=self.partition,
            label=self.label,
            score=self.score,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_rule(code: str, title: str) -> ParameterRule:
    """Starts a parameter rule in status planned."""
    return ParameterRule(
        code=code,
        title=title,
        quantity=0,
        bytes_scanned=0,
        sample_rate=0.0,
        retries=0,
        partition="",
        label="",
        score=0.0,
        phone="",
        status=ParameterRuleStatus.PLANNED,
    )


class ParameterRuleStep(Protocol):
    """One step of the parameter rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterRule, value: float) -> float: ...


@dataclass
class FlaggedParameterRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentParameterRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingParameterRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumParameterRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ParameterRuleEngine:
    """Runs the parameter rule steps in order and keeps a trace of each."""

    steps: list[ParameterRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterRule) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ParameterRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_rule_engine(flags: Registry) -> ParameterRuleEngine:
    return ParameterRuleEngine(
        steps=[FlaggedParameterRuleAdjuster(flags=flags, flag="parameter-rule-seasonal", percent=6.2), PercentParameterRuleAdjuster(percent=-19.5), RoundingParameterRuleAdjuster(step=5.0), MinimumParameterRuleAdjuster(minimum=47.9)],
        trace=[],
        floor=1.3,
        ceiling=88841.6,
    )


@dataclass
class ParameterRuleView:
    """How screens and exports show a parameter rule."""

    code_text: str
    title: str
    quantity_text: str
    bytes_scanned: str
    sample_rate_text: str
    retries_text: str
    partition: str
    label: str
    score_text: str
    phone: str
    status_label: str


def to_parameter_rule_view(item: ParameterRule) -> ParameterRuleView:
    return ParameterRuleView(
        code_text=item.code,
        title=item.title,
        quantity_text=str(item.quantity),
        bytes_scanned=str(item.bytes_scanned),
        sample_rate_text=format(item.sample_rate, ".2f"),
        retries_text=str(item.retries),
        partition=truncate(item.partition, 64),
        label=item.label,
        score_text=format(item.score, ".2f"),
        phone=truncate(item.phone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_rule_views(items: list[ParameterRule]) -> list[ParameterRuleView]:
    views: list[ParameterRuleView] = []
    for item in items:
        views.append(to_parameter_rule_view(item))
    return views


def sum_parameter_rule_view(view: ParameterRuleView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_quantity) + float(parsed_bytes_scanned) + parsed_sample_rate


@dataclass
class ParameterRuleReport:
    """Totals of parameter rules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_parameter_rule_report(title: str, items: list[ParameterRule], clock: Clock) -> ParameterRuleReport:
    groups: dict[str, list[ParameterRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ParameterRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_parameter_rule_code(code: str) -> str:
    """Puts a parameter rule code in its canonical PR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PR-"):
        return clean
    return f"PR-{clean.replace(' ', '-')}"


def probe_parameter_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_parameter_rule(score: float) -> str:
    """Names the band a parameter rule score falls in."""
    if score < 15.7:
        return "watch"
    if score < 21.1:
        return "ok"
    if score < 33.3:
        return "minimal"
    return "high"
