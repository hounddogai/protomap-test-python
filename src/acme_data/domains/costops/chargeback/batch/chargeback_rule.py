"""Chargeback rules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackRuleStatus(StrEnum):
    """Where a chargeback rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ChargebackRule:
    """The record of a chargeback rule and its current status."""

    code: str
    title: str
    retries: int
    grace_days: int
    limit: int
    unit: str
    pinned: bool
    visible: bool
    status: ChargebackRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ChargebackRuleStatus) -> bool:
        match self.status:
            case ChargebackRuleStatus.IDLE:
                return next_ == ChargebackRuleStatus.STOPPED
            case ChargebackRuleStatus.WARMING:
                match next_:
                    case ChargebackRuleStatus.DRAINING | ChargebackRuleStatus.STOPPED:
                        return True
                return False
            case ChargebackRuleStatus.READY:
                match next_:
                    case ChargebackRuleStatus.DRAINING | ChargebackRuleStatus.STOPPED:
                        return True
                return False
            case ChargebackRuleStatus.DRAINING:
                return next_ == ChargebackRuleStatus.STOPPED
        return False

    def move_to(self, next_: ChargebackRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(float(self.limit) + float(self.retries), 2)

    def copy(self) -> ChargebackRule:
        return ChargebackRule(
            code=self.code,
            title=self.title,
            retries=self.retries,
            grace_days=self.grace_days,
            limit=self.limit,
            unit=self.unit,
            pinned=self.pinned,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_chargeback_rule(code: str, title: str) -> ChargebackRule:
    """Starts a chargeback rule in status idle."""
    return ChargebackRule(
        code=code,
        title=title,
        retries=0,
        grace_days=0,
        limit=0,
        unit="",
        pinned=False,
        visible=False,
        status=ChargebackRuleStatus.IDLE,
    )


class ChargebackRuleRule(Protocol):
    """A rule a chargeback rule must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackRule) -> list[str]: ...


@dataclass
class ChargebackRuleRequiredUnitRule:
    message: str

    def check(self, item: ChargebackRule) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackRuleUnitLengthRule:
    max_length: int

    def check(self, item: ChargebackRule) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackRuleCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackRuleRequiredCodeRule:
    message: str

    def check(self, item: ChargebackRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackRulePinnedGuardRule:
    limit: int

    def check(self, item: ChargebackRule) -> list[str]:
        if item.pinned and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ChargebackRuleCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackRuleValidator:
    """Runs every rule of a chargeback rule."""

    rules: list[ChargebackRuleRule]

    def validate(self, item: ChargebackRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_rule_validator() -> ChargebackRuleValidator:
    return ChargebackRuleValidator(
        rules=[ChargebackRuleRequiredUnitRule(message="chargeback rule needs a value"), ChargebackRuleUnitLengthRule(max_length=16), ChargebackRuleCodePrefixRule(prefix="ACM"), ChargebackRuleRequiredCodeRule(message="chargeback rule needs this field"), ChargebackRulePinnedGuardRule(limit=64), ChargebackRuleCodeLengthRule(max_length=120)],
    )


class ChargebackRuleStep(Protocol):
    """One step of the chargeback rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackRule, value: float) -> float: ...


@dataclass
class MinimumChargebackRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentChargebackRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedChargebackRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitChargebackRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ChargebackRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackRuleEngine:
    """Runs the chargeback rule steps in order and keeps a trace of each."""

    steps: list[ChargebackRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackRule) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_rule_engine(flags: Registry) -> ChargebackRuleEngine:
    return ChargebackRuleEngine(
        steps=[MinimumChargebackRuleAdjuster(minimum=47.3), PercentChargebackRuleAdjuster(percent=-0.6), TieredChargebackRuleAdjuster(bounds=[1022.0, 3936.0, 4493.0], rates=[1.02, 1.05, 0.86]), FlaggedChargebackRuleAdjuster(flags=flags, flag="chargeback-rule-seasonal", percent=3.1), UnitChargebackRuleAdjuster(factors={"online": 0.71, "east": 0.87})],
        trace=[],
        floor=4.9,
        ceiling=69543.5,
    )


@dataclass
class ChargebackRuleView:
    """How screens and exports show a chargeback rule."""

    code_text: str
    title: str
    retries: str
    grace_days: str
    limit: str
    unit: str
    pinned: str
    visible: str
    status_label: str


def to_chargeback_rule_view(item: ChargebackRule) -> ChargebackRuleView:
    return ChargebackRuleView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 120),
        retries=str(item.retries),
        grace_days=str(item.grace_days),
        limit=str(item.limit),
        unit=item.unit,
        pinned=f"{item.pinned}",
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_rule_views(items: list[ChargebackRule]) -> list[ChargebackRuleView]:
    views: list[ChargebackRuleView] = []
    for item in items:
        views.append(to_chargeback_rule_view(item))
    return views


def sum_chargeback_rule_view(view: ChargebackRuleView) -> float:
    parsed_retries = int(view.retries)
    parsed_grace_days = int(view.grace_days)
    parsed_limit = int(view.limit)
    return float(parsed_retries) + float(parsed_grace_days) + float(parsed_limit)


@dataclass
class ChargebackRuleReport:
    """Totals of chargeback rules by unit."""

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


def build_chargeback_rule_report(title: str, items: list[ChargebackRule], clock: Clock) -> ChargebackRuleReport:
    groups: dict[str, list[ChargebackRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ChargebackRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_chargeback_rule(score: float) -> str:
    """Names the band a chargeback rule score falls in."""
    if score < 34.4:
        return "critical"
    if score < 35.1:
        return "elevated"
    if score < 82.7:
        return "watch"
    if score < 90.3:
        return "low"
    return "medium"


def chargeback_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57520.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57520.0:
            break
        spent += amount
        accepted += 1
    return accepted
