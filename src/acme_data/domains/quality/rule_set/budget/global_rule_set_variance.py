"""Global rule set variances: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.mapping.legacy_check_run_mapping import (
    LegacyCheckRunMapping,
    legacy_check_run_mapping_weight,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class GlobalRuleSetVarianceStatus(StrEnum):
    """Where a global rule set variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalRuleSetVariance:
    """A global rule set variance as the rule set team keeps it."""

    code: str
    title: str
    cost: float
    timezone: str
    starts_at: int
    country: str
    visible: bool
    retries: int
    unit: str
    summary: str
    status: GlobalRuleSetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetVarianceStatus) -> bool:
        match self.status:
            case GlobalRuleSetVarianceStatus.REQUESTED:
                match next_:
                    case GlobalRuleSetVarianceStatus.GRANTED | GlobalRuleSetVarianceStatus.REVOKED:
                        return True
                return False
            case GlobalRuleSetVarianceStatus.GRANTED:
                match next_:
                    case GlobalRuleSetVarianceStatus.EXPIRED:
                        return True
                return False
            case GlobalRuleSetVarianceStatus.REVOKED:
                return next_ == GlobalRuleSetVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalRuleSetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.starts_at) + float(self.retries), 2)

    def copy(self) -> GlobalRuleSetVariance:
        return GlobalRuleSetVariance(
            code=self.code,
            title=self.title,
            cost=self.cost,
            timezone=self.timezone,
            starts_at=self.starts_at,
            country=self.country,
            visible=self.visible,
            retries=self.retries,
            unit=self.unit,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_rule_set_variance(code: str, title: str) -> GlobalRuleSetVariance:
    """Starts a global rule set variance in status requested."""
    return GlobalRuleSetVariance(
        code=code,
        title=title,
        cost=0.0,
        timezone="",
        starts_at=0,
        country="",
        visible=False,
        retries=0,
        unit="",
        summary="",
        status=GlobalRuleSetVarianceStatus.REQUESTED,
    )


class GlobalRuleSetVarianceRule(Protocol):
    """A rule a global rule set variance must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetVariance) -> list[str]: ...


@dataclass
class GlobalRuleSetVarianceRequiredTitleRule:
    message: str

    def check(self, item: GlobalRuleSetVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetVarianceAllowedCountryRule:
    allowed: list[str]

    def check(self, item: GlobalRuleSetVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is missing"]
        return []


@dataclass
class GlobalRuleSetVarianceCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetVarianceValidator:
    """Runs every rule of a global rule set variance."""

    rules: list[GlobalRuleSetVarianceRule]

    def validate(self, item: GlobalRuleSetVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRuleSetVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_variance_validator() -> GlobalRuleSetVarianceValidator:
    return GlobalRuleSetVarianceValidator(
        rules=[GlobalRuleSetVarianceRequiredTitleRule(message="global rule set variance needs an entry"), GlobalRuleSetVarianceAllowedCountryRule(allowed=["scheduled", "pending"]), GlobalRuleSetVarianceCodeLengthRule(max_length=3600)],
    )


class GlobalRuleSetVarianceFactor(Protocol):
    """One step of the global rule set variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRuleSetVariance, value: float) -> float: ...


@dataclass
class FlaggedGlobalRuleSetVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalRuleSetVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryGlobalRuleSetVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalRuleSetVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalRuleSetVarianceRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: GlobalRuleSetVariance, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class GlobalRuleSetVarianceEngine:
    """Runs the global rule set variance steps in order and keeps a trace of each."""

    steps: list[GlobalRuleSetVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalRuleSetVariance) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRuleSetVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_rule_set_variance_engine(flags: Registry) -> GlobalRuleSetVarianceEngine:
    return GlobalRuleSetVarianceEngine(
        steps=[FlaggedGlobalRuleSetVarianceAdjuster(flags=flags, flag="global-rule-set-variance-fallback", percent=-5.7), CountryGlobalRuleSetVarianceAdjuster(factors={"north": 1.03, "central": 0.76, "online": 1.19}), GlobalRuleSetVarianceRetriesOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=3.6,
        ceiling=97936.8,
    )


@dataclass
class GlobalRuleSetVarianceView:
    """How screens and exports show a global rule set variance."""

    code_text: str
    title: str
    cost: str
    timezone: str
    starts_at: str
    country: str
    visible: str
    retries_text: str
    unit: str
    summary_text: str
    status_label: str


def to_global_rule_set_variance_view(item: GlobalRuleSetVariance) -> GlobalRuleSetVarianceView:
    return GlobalRuleSetVarianceView(
        code_text=item.code,
        title=truncate(item.title, 80),
        cost=format(item.cost, ".2f"),
        timezone=truncate(item.timezone, 80),
        starts_at=str(item.starts_at),
        country=truncate(item.country, 64),
        visible=f"{item.visible}",
        retries_text=str(item.retries),
        unit=truncate(item.unit, 40),
        summary_text=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_global_rule_set_variance_views(items: list[GlobalRuleSetVariance]) -> list[GlobalRuleSetVarianceView]:
    views: list[GlobalRuleSetVarianceView] = []
    for item in items:
        views.append(to_global_rule_set_variance_view(item))
    return views


def sum_global_rule_set_variance_view(view: GlobalRuleSetVarianceView) -> float:
    parsed_cost = float(view.cost)
    parsed_starts_at = int(view.starts_at)
    parsed_retries = int(view.retries_text)
    return parsed_cost + float(parsed_starts_at) + float(parsed_retries)


def global_rule_set_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def global_rule_set_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90253.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90253.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_rule_set_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_check_run_mappings_for_variance(items: list[LegacyCheckRunMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_rule_set_variances_from_mapping(
    items: list[LegacyCheckRunMapping],
) -> list[GlobalRuleSetVariance]:
    out: list[GlobalRuleSetVariance] = []
    for item in items:
        derived = new_global_rule_set_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_global_rule_set_variance(item: GlobalRuleSetVariance) -> float:
    return legacy_check_run_mapping_weight(1, True)
