"""Expectation summaries: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.variance.check_run_digest import check_run_digest_bucket
from acme_data.domains.quality.check_run.variance.check_run_variance import CheckRunVariance
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExpectationSummaryStatus(StrEnum):
    """Where a expectation summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExpectationSummary:
    """A expectation summary. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    watermark: int
    owner_team: str
    updated_at: int
    cost: float
    bytes_scanned: int
    ratio: float
    status: ExpectationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExpectationSummaryStatus) -> bool:
        match self.status:
            case ExpectationSummaryStatus.IDLE:
                return next_ == ExpectationSummaryStatus.WARMING
            case ExpectationSummaryStatus.WARMING:
                match next_:
                    case ExpectationSummaryStatus.READY:
                        return True
                return False
            case ExpectationSummaryStatus.READY:
                match next_:
                    case ExpectationSummaryStatus.DRAINING | ExpectationSummaryStatus.STOPPED:
                        return True
                return False
            case ExpectationSummaryStatus.DRAINING:
                match next_:
                    case ExpectationSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) + self.ratio, 2)

    def copy(self) -> ExpectationSummary:
        return ExpectationSummary(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            watermark=self.watermark,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            cost=self.cost,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_expectation_summary(code: str, label: str) -> ExpectationSummary:
    """Starts a expectation summary in status idle."""
    return ExpectationSummary(
        code=code,
        label=label,
        quantity=0,
        watermark=0,
        owner_team="",
        updated_at=0,
        cost=0.0,
        bytes_scanned=0,
        ratio=0.0,
        status=ExpectationSummaryStatus.IDLE,
    )


class ExpectationSummaryRule(Protocol):
    """A rule a expectation summary must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationSummary) -> list[str]: ...


@dataclass
class ExpectationSummaryRequiredLabelRule:
    message: str

    def check(self, item: ExpectationSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationSummaryOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExpectationSummary) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationSummaryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationSummary) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationSummaryValidator:
    """Runs every rule of a expectation summary."""

    rules: list[ExpectationSummaryRule]

    def validate(self, item: ExpectationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_summary_validator() -> ExpectationSummaryValidator:
    return ExpectationSummaryValidator(
        rules=[ExpectationSummaryRequiredLabelRule(message="expectation summary needs a value"), ExpectationSummaryOwnerTeamLengthRule(max_length=16), ExpectationSummaryUpdatedAtRangeRule(min=16, max=32), ExpectationSummaryCodePrefixRule(prefix="Q"), ExpectationSummaryCodeLengthRule(max_length=1000)],
    )


class ExpectationSummaryAdjuster(Protocol):
    """One step of the expectation summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationSummary, value: float) -> float: ...


@dataclass
class OwnerTeamExpectationSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExpectationSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExpectationSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExpectationSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExpectationSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingExpectationSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationSummaryEngine:
    """Runs the expectation summary steps in order and keeps a trace of each."""

    steps: list[ExpectationSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationSummary) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ExpectationSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_summary_engine(flags: Registry) -> ExpectationSummaryEngine:
    return ExpectationSummaryEngine(
        steps=[OwnerTeamExpectationSummaryAdjuster(factors={"north": 1.25, "online": 1.17}), TieredExpectationSummaryAdjuster(bounds=[540.0, 580.0, 4852.0, 9676.0], rates=[1.05, 0.92, 1.13, 0.81]), PercentExpectationSummaryAdjuster(percent=5.7), FlaggedExpectationSummaryAdjuster(flags=flags, flag="expectation-summary-manual", percent=8.3), MinimumExpectationSummaryAdjuster(minimum=23.8), RoundingExpectationSummaryAdjuster(step=0.25)],
        trace=[],
        floor=4.3,
        ceiling=6144.9,
    )


@dataclass
class ExpectationSummaryView:
    """How screens and exports show a expectation summary."""

    code: str
    label_text: str
    quantity: str
    watermark_text: str
    owner_team_text: str
    updated_at: str
    cost_text: str
    bytes_scanned_text: str
    ratio: str
    status_label: str


def to_expectation_summary_view(item: ExpectationSummary) -> ExpectationSummaryView:
    return ExpectationSummaryView(
        code=truncate(item.code, 40),
        label_text=item.label,
        quantity=str(item.quantity),
        watermark_text=str(item.watermark),
        owner_team_text=item.owner_team,
        updated_at=str(item.updated_at),
        cost_text=format(item.cost, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_summary_views(items: list[ExpectationSummary]) -> list[ExpectationSummaryView]:
    views: list[ExpectationSummaryView] = []
    for item in items:
        views.append(to_expectation_summary_view(item))
    return views


def sum_expectation_summary_view(view: ExpectationSummaryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_watermark = int(view.watermark_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_quantity) + float(parsed_watermark) + float(parsed_updated_at)


def classify_expectation_summary(score: float) -> str:
    """Names the band a expectation summary score falls in."""
    if score < 35.0:
        return "low"
    if score < 41.3:
        return "elevated"
    if score < 79.9:
        return "ok"
    if score < 94.1:
        return "watch"
    return "critical"


def expectation_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29613.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29613.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_expectation_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_check_run_variances_for_summary(items: list[CheckRunVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_expectation_summaries_from_variance(items: list[CheckRunVariance]) -> list[ExpectationSummary]:
    out: list[ExpectationSummary] = []
    for item in items:
        derived = new_expectation_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_expectation_summary(item: ExpectationSummary) -> str:
    return check_run_digest_bucket(item.projected_value())
