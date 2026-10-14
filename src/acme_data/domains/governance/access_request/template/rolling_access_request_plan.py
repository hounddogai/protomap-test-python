"""Rolling access request plans: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.variance.consent_variance import ConsentVariance
from acme_data.domains.governance.consent.variance.lenient_consent_forecast import classify_lenient_consent_forecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingAccessRequestPlanStatus(StrEnum):
    """Where a rolling access request plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingAccessRequestPlan:
    """A rolling access request plan. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    grace_days: int
    retries: int
    pinned: bool
    external_ref: str
    currency: str
    budget: float
    timezone: str
    window_days: int
    status: RollingAccessRequestPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestPlanStatus) -> bool:
        match self.status:
            case RollingAccessRequestPlanStatus.OPEN:
                return next_ == RollingAccessRequestPlanStatus.IN_REVIEW or next_ == RollingAccessRequestPlanStatus.RESOLVED
            case RollingAccessRequestPlanStatus.IN_REVIEW:
                return next_ == RollingAccessRequestPlanStatus.ARCHIVED
            case RollingAccessRequestPlanStatus.RESOLVED:
                return next_ == RollingAccessRequestPlanStatus.REOPENED or next_ == RollingAccessRequestPlanStatus.ARCHIVED
            case RollingAccessRequestPlanStatus.REOPENED:
                return next_ == RollingAccessRequestPlanStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingAccessRequestPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling access request plan'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) - float(self.grace_days), 2)

    def copy(self) -> RollingAccessRequestPlan:
        return RollingAccessRequestPlan(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            grace_days=self.grace_days,
            retries=self.retries,
            pinned=self.pinned,
            external_ref=self.external_ref,
            currency=self.currency,
            budget=self.budget,
            timezone=self.timezone,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_access_request_plan(code: str, name: str) -> RollingAccessRequestPlan:
    """Starts a rolling access request plan in status open."""
    return RollingAccessRequestPlan(
        code=code,
        name=name,
        null_ratio=0.0,
        grace_days=0,
        retries=0,
        pinned=False,
        external_ref="",
        currency="",
        budget=0.0,
        timezone="",
        window_days=0,
        status=RollingAccessRequestPlanStatus.OPEN,
    )


class RollingAccessRequestPlanRule(Protocol):
    """A rule a rolling access request plan must pass. Check returns its problems, or none."""

    def check(self, item: RollingAccessRequestPlan) -> list[str]: ...


@dataclass
class RollingAccessRequestPlanCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingAccessRequestPlan) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAccessRequestPlanPinnedGuardRule:
    limit: float

    def check(self, item: RollingAccessRequestPlan) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollingAccessRequestPlanNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingAccessRequestPlan) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingAccessRequestPlanAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: RollingAccessRequestPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is stale"]
        return []


@dataclass
class RollingAccessRequestPlanRequiredNameRule:
    message: str

    def check(self, item: RollingAccessRequestPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestPlanValidator:
    """Runs every rule of a rolling access request plan."""

    rules: list[RollingAccessRequestPlanRule]

    def validate(self, item: RollingAccessRequestPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingAccessRequestPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAccessRequestPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_access_request_plan_validator() -> RollingAccessRequestPlanValidator:
    return RollingAccessRequestPlanValidator(
        rules=[RollingAccessRequestPlanCurrencyLengthRule(max_length=255), RollingAccessRequestPlanPinnedGuardRule(limit=9.8), RollingAccessRequestPlanNullRatioRangeRule(min=7.5, max=2190.0), RollingAccessRequestPlanAllowedExternalRefRule(allowed=[]), RollingAccessRequestPlanRequiredNameRule(message="rolling access request plan needs a value")],
    )


class RollingAccessRequestPlanAdjuster(Protocol):
    """One step of the rolling access request plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAccessRequestPlan, value: float) -> float: ...


@dataclass
class MinimumRollingAccessRequestPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingAccessRequestPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameRollingAccessRequestPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingAccessRequestPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingAccessRequestPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingAccessRequestPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingAccessRequestPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingAccessRequestPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingAccessRequestPlanEngine:
    """Runs the rolling access request plan steps in order and keeps a trace of each."""

    steps: list[RollingAccessRequestPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingAccessRequestPlan) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingAccessRequestPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_access_request_plan_engine() -> RollingAccessRequestPlanEngine:
    return RollingAccessRequestPlanEngine(
        steps=[MinimumRollingAccessRequestPlanAdjuster(minimum=14.0), NameRollingAccessRequestPlanAdjuster(factors={"south": 1.18, "online": 0.89, "retail": 1.03}), TieredRollingAccessRequestPlanAdjuster(bounds=[304.0, 405.0, 2584.0], rates=[1.19, 0.88, 1.18]), RoundingRollingAccessRequestPlanAdjuster(step=0.1)],
        trace=[],
        floor=3.6,
        ceiling=42513.5,
    )


@dataclass
class RollingAccessRequestPlanReport:
    """Totals of rolling access request plans by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_access_request_plan_report(
    title: str,
    items: list[RollingAccessRequestPlan],
    clock: Clock,
) -> RollingAccessRequestPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingAccessRequestPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_access_request_plan_code(code: str) -> str:
    """Puts a rolling access request plan code in its canonical RARP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARP-"):
        return clean
    return f"RARP-{clean.replace(' ', '-')}"


def rolling_access_request_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def rolling_access_request_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_rolling_access_request_plan(score: float) -> str:
    """Names the band a rolling access request plan score falls in."""
    if score < 39.5:
        return "elevated"
    if score < 58.9:
        return "critical"
    if score < 68.5:
        return "ok"
    if score < 92.2:
        return "low"
    return "minimal"


def summarize_consent_variances_for_plan(items: list[ConsentVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_access_request_plans_from_variance(
    items: list[ConsentVariance],
) -> list[RollingAccessRequestPlan]:
    out: list[RollingAccessRequestPlan] = []
    for item in items:
        derived = new_rolling_access_request_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_rolling_access_request_plan(item: RollingAccessRequestPlan) -> str:
    return classify_lenient_consent_forecast(item.projected_load())
