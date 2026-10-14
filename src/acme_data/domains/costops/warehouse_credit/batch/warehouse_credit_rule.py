"""Warehouse credit rules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditRuleStatus(StrEnum):
    """Where a warehouse credit rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditRule:
    """The record of a warehouse credit rule and its current status."""

    code: str
    label: str
    sample_rate: float
    ceiling: float
    bytes_scanned: int
    status: WarehouseCreditRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditRuleStatus) -> bool:
        match self.status:
            case WarehouseCreditRuleStatus.IDLE:
                return next_ == WarehouseCreditRuleStatus.STOPPED
            case WarehouseCreditRuleStatus.WARMING:
                match next_:
                    case WarehouseCreditRuleStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditRuleStatus.READY:
                match next_:
                    case WarehouseCreditRuleStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditRuleStatus.DRAINING:
                match next_:
                    case WarehouseCreditRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.ceiling, 2)

    def copy(self) -> WarehouseCreditRule:
        return WarehouseCreditRule(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_rule(code: str, label: str) -> WarehouseCreditRule:
    """Starts a warehouse credit rule in status idle."""
    return WarehouseCreditRule(
        code=code,
        label=label,
        sample_rate=0.0,
        ceiling=0.0,
        bytes_scanned=0,
        status=WarehouseCreditRuleStatus.IDLE,
    )


class WarehouseCreditRuleRule(Protocol):
    """A rule a warehouse credit rule must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditRule) -> list[str]: ...


@dataclass
class WarehouseCreditRuleLabelLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditRuleCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditRuleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditRule) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditRuleRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditRuleValidator:
    """Runs every rule of a warehouse credit rule."""

    rules: list[WarehouseCreditRuleRule]

    def validate(self, item: WarehouseCreditRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_rule_validator() -> WarehouseCreditRuleValidator:
    return WarehouseCreditRuleValidator(
        rules=[WarehouseCreditRuleLabelLengthRule(max_length=255), WarehouseCreditRuleCodeLengthRule(max_length=255), WarehouseCreditRuleCeilingRangeRule(min=0.3, max=2756.5), WarehouseCreditRuleRequiredLabelRule(message="warehouse credit rule needs an entry")],
    )


class WarehouseCreditRuleStep(Protocol):
    """One step of the warehouse credit rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditRule, value: float) -> float: ...


@dataclass
class PercentWarehouseCreditRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWarehouseCreditRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WarehouseCreditRuleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: WarehouseCreditRule, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class LabelWarehouseCreditRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WarehouseCreditRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WarehouseCreditRuleEngine:
    """Runs the warehouse credit rule steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WarehouseCreditRule) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_warehouse_credit_rule_engine() -> WarehouseCreditRuleEngine:
    return WarehouseCreditRuleEngine(
        steps=[PercentWarehouseCreditRuleAdjuster(percent=-7.5), MinimumWarehouseCreditRuleAdjuster(minimum=47.0), WarehouseCreditRuleSampleRateOffsetAdjuster(weight=1.31), LabelWarehouseCreditRuleAdjuster(factors={"retail": 1.2, "south": 0.96})],
        trace=[],
        floor=4.3,
        ceiling=31215.9,
    )


@dataclass
class WarehouseCreditRuleView:
    """How screens and exports show a warehouse credit rule."""

    code_text: str
    label: str
    sample_rate_text: str
    ceiling: str
    bytes_scanned_text: str
    status_label: str


def to_warehouse_credit_rule_view(item: WarehouseCreditRule) -> WarehouseCreditRuleView:
    return WarehouseCreditRuleView(
        code_text=item.code,
        label=item.label,
        sample_rate_text=format(item.sample_rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_rule_views(items: list[WarehouseCreditRule]) -> list[WarehouseCreditRuleView]:
    views: list[WarehouseCreditRuleView] = []
    for item in items:
        views.append(to_warehouse_credit_rule_view(item))
    return views


def sum_warehouse_credit_rule_view(view: WarehouseCreditRuleView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_ceiling = float(view.ceiling)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_sample_rate + parsed_ceiling + float(parsed_bytes_scanned)


@dataclass
class WarehouseCreditRuleReport:
    """Totals of warehouse credit rules by label."""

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


def build_warehouse_credit_rule_report(
    title: str,
    items: list[WarehouseCreditRule],
    clock: Clock,
) -> WarehouseCreditRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4921.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4921.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_warehouse_credit_rule(score: float) -> str:
    """Names the band a warehouse credit rule score falls in."""
    if score < 31.4:
        return "medium"
    if score < 36.5:
        return "ok"
    if score < 99.0:
        return "elevated"
    return "low"


def warehouse_credit_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
