"""Seasonal tag policy budgets: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_digest import TagPolicyDigest
from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_record import tag_policy_record_weight
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalTagPolicyBudgetStatus(StrEnum):
    """Where a seasonal tag policy budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalTagPolicyBudget:
    """One seasonal tag policy budget, with what the planners need to act on it."""

    code: str
    name: str
    ratio: float
    source: str
    title: str
    locale: str
    duration_minutes: int
    drift: float
    label: str
    status: SeasonalTagPolicyBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTagPolicyBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTagPolicyBudgetStatus) -> bool:
        match self.status:
            case SeasonalTagPolicyBudgetStatus.REQUESTED:
                match next_:
                    case SeasonalTagPolicyBudgetStatus.REVOKED:
                        return True
                return False
            case SeasonalTagPolicyBudgetStatus.GRANTED:
                match next_:
                    case SeasonalTagPolicyBudgetStatus.REVOKED | SeasonalTagPolicyBudgetStatus.EXPIRED:
                        return True
                return False
            case SeasonalTagPolicyBudgetStatus.REVOKED:
                match next_:
                    case SeasonalTagPolicyBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalTagPolicyBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal tag policy budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.ratio - self.drift, 2)

    def copy(self) -> SeasonalTagPolicyBudget:
        return SeasonalTagPolicyBudget(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            source=self.source,
            title=self.title,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            drift=self.drift,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_tag_policy_budget(code: str, name: str) -> SeasonalTagPolicyBudget:
    """Starts a seasonal tag policy budget in status requested."""
    return SeasonalTagPolicyBudget(
        code=code,
        name=name,
        ratio=0.0,
        source="",
        title="",
        locale="",
        duration_minutes=0,
        drift=0.0,
        label="",
        status=SeasonalTagPolicyBudgetStatus.REQUESTED,
    )


class SeasonalTagPolicyBudgetRule(Protocol):
    """A rule a seasonal tag policy budget must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTagPolicyBudget) -> list[str]: ...


@dataclass
class SeasonalTagPolicyBudgetRequiredSourceRule:
    message: str

    def check(self, item: SeasonalTagPolicyBudget) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTagPolicyBudgetCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalTagPolicyBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTagPolicyBudgetSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalTagPolicyBudget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTagPolicyBudgetDriftRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalTagPolicyBudget) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalTagPolicyBudgetTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalTagPolicyBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTagPolicyBudgetValidator:
    """Runs every rule of a seasonal tag policy budget."""

    rules: list[SeasonalTagPolicyBudgetRule]

    def validate(self, item: SeasonalTagPolicyBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalTagPolicyBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTagPolicyBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_tag_policy_budget_validator() -> SeasonalTagPolicyBudgetValidator:
    return SeasonalTagPolicyBudgetValidator(
        rules=[SeasonalTagPolicyBudgetRequiredSourceRule(message="seasonal tag policy budget needs a value"), SeasonalTagPolicyBudgetCodeLengthRule(max_length=32), SeasonalTagPolicyBudgetSourceLengthRule(max_length=86400), SeasonalTagPolicyBudgetDriftRangeRule(min=8.4, max=359.1), SeasonalTagPolicyBudgetTitleLengthRule(max_length=1000)],
    )


class SeasonalTagPolicyBudgetModifier(Protocol):
    """One step of the seasonal tag policy budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float: ...


@dataclass
class PercentSeasonalTagPolicyBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalTagPolicyBudgetDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredSeasonalTagPolicyBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalTagPolicyBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalTagPolicyBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceSeasonalTagPolicyBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalTagPolicyBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalTagPolicyBudgetEngine:
    """Runs the seasonal tag policy budget steps in order and keeps a trace of each."""

    steps: list[SeasonalTagPolicyBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalTagPolicyBudget) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[SeasonalTagPolicyBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_tag_policy_budget_engine() -> SeasonalTagPolicyBudgetEngine:
    return SeasonalTagPolicyBudgetEngine(
        steps=[PercentSeasonalTagPolicyBudgetAdjuster(percent=8.0), SeasonalTagPolicyBudgetDurationMinutesOffsetAdjuster(weight=0.59), TieredSeasonalTagPolicyBudgetAdjuster(bounds=[3558.0, 7147.0, 8806.0], rates=[0.94, 1.19, 0.98]), RoundingSeasonalTagPolicyBudgetAdjuster(step=0.1), MinimumSeasonalTagPolicyBudgetAdjuster(minimum=20.4), SourceSeasonalTagPolicyBudgetAdjuster(factors={"south": 0.74, "west": 1.32})],
        trace=[],
        floor=1.1,
        ceiling=15735.1,
    )


@dataclass
class SeasonalTagPolicyBudgetView:
    """How screens and exports show a seasonal tag policy budget."""

    code: str
    name_text: str
    ratio: str
    source: str
    title: str
    locale: str
    duration_minutes: str
    drift: str
    label_text: str
    status_label: str


def to_seasonal_tag_policy_budget_view(item: SeasonalTagPolicyBudget) -> SeasonalTagPolicyBudgetView:
    return SeasonalTagPolicyBudgetView(
        code=item.code,
        name_text=truncate(item.name, 40),
        ratio=format(item.ratio, ".2f"),
        source=truncate(item.source, 40),
        title=item.title,
        locale=truncate(item.locale, 120),
        duration_minutes=str(item.duration_minutes),
        drift=format(item.drift, ".2f"),
        label_text=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_tag_policy_budget_views(items: list[SeasonalTagPolicyBudget]) -> list[SeasonalTagPolicyBudgetView]:
    views: list[SeasonalTagPolicyBudgetView] = []
    for item in items:
        views.append(to_seasonal_tag_policy_budget_view(item))
    return views


def sum_seasonal_tag_policy_budget_view(view: SeasonalTagPolicyBudgetView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_drift = float(view.drift)
    return parsed_ratio + float(parsed_duration_minutes) + parsed_drift


def classify_seasonal_tag_policy_budget(score: float) -> str:
    """Names the band a seasonal tag policy budget score falls in."""
    if score < 13.2:
        return "critical"
    if score < 55.0:
        return "high"
    if score < 97.4:
        return "minimal"
    return "elevated"


def seasonal_tag_policy_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_tag_policy_digests_for_budget(items: list[TagPolicyDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_tag_policy_budgets_from_digest(items: list[TagPolicyDigest]) -> list[SeasonalTagPolicyBudget]:
    out: list[SeasonalTagPolicyBudget] = []
    for item in items:
        derived = new_seasonal_tag_policy_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_seasonal_tag_policy_budget(item: SeasonalTagPolicyBudget) -> float:
    return tag_policy_record_weight(9, True)
