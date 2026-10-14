"""Manual profile baselines: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_preference.expectation_plan import ExpectationPlan
from acme_data.domains.quality.expectation.expectation_preference.manual_expectation_entry import (
    classify_manual_expectation_entry,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualProfileBaselineStatus(StrEnum):
    """Where a manual profile baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualProfileBaseline:
    """One manual profile baseline, with what the planners need to act on it."""

    code: str
    title: str
    column: str
    country: str
    schema_version: int
    status: ManualProfileBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualProfileBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualProfileBaselineStatus) -> bool:
        match self.status:
            case ManualProfileBaselineStatus.REQUESTED:
                match next_:
                    case ManualProfileBaselineStatus.GRANTED:
                        return True
                return False
            case ManualProfileBaselineStatus.GRANTED:
                return next_ == ManualProfileBaselineStatus.REVOKED or next_ == ManualProfileBaselineStatus.EXPIRED
            case ManualProfileBaselineStatus.REVOKED:
                match next_:
                    case ManualProfileBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualProfileBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual profile baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ManualProfileBaseline:
        return ManualProfileBaseline(
            code=self.code,
            title=self.title,
            column=self.column,
            country=self.country,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_profile_baseline(code: str, title: str) -> ManualProfileBaseline:
    """Starts a manual profile baseline in status requested."""
    return ManualProfileBaseline(
        code=code,
        title=title,
        column="",
        country="",
        schema_version=0,
        status=ManualProfileBaselineStatus.REQUESTED,
    )


class ManualProfileBaselineRule(Protocol):
    """A rule a manual profile baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualProfileBaseline) -> list[str]: ...


@dataclass
class ManualProfileBaselineRequiredTitleRule:
    message: str

    def check(self, item: ManualProfileBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileBaselineRequiredColumnRule:
    message: str

    def check(self, item: ManualProfileBaseline) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualProfileBaselineCodeLengthRule:
    max_length: int

    def check(self, item: ManualProfileBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualProfileBaselineValidator:
    """Runs every rule of a manual profile baseline."""

    rules: list[ManualProfileBaselineRule]

    def validate(self, item: ManualProfileBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualProfileBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualProfileBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_profile_baseline_validator() -> ManualProfileBaselineValidator:
    return ManualProfileBaselineValidator(
        rules=[ManualProfileBaselineRequiredTitleRule(message="manual profile baseline needs this field"), ManualProfileBaselineRequiredColumnRule(message="manual profile baseline needs this field"), ManualProfileBaselineCodeLengthRule(max_length=255)],
    )


class ManualProfileBaselineModifier(Protocol):
    """One step of the manual profile baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualProfileBaseline, value: float) -> float: ...


@dataclass
class PercentManualProfileBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualProfileBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualProfileBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualProfileBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualProfileBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualProfileBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualProfileBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualProfileBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualProfileBaselineSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ManualProfileBaseline, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class ManualProfileBaselineEngine:
    """Runs the manual profile baseline steps in order and keeps a trace of each."""

    steps: list[ManualProfileBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualProfileBaseline) -> float:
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

    def evaluate_all(self, items: list[ManualProfileBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_profile_baseline_engine() -> ManualProfileBaselineEngine:
    return ManualProfileBaselineEngine(
        steps=[PercentManualProfileBaselineAdjuster(percent=7.6), MinimumManualProfileBaselineAdjuster(minimum=18.0), RoundingManualProfileBaselineAdjuster(step=0.05), TieredManualProfileBaselineAdjuster(bounds=[3301.0, 6873.0, 7176.0, 9050.0], rates=[1.1, 0.82, 0.98, 0.83]), ManualProfileBaselineSchemaVersionOffsetAdjuster(weight=1.55)],
        trace=[],
        floor=2.1,
        ceiling=50968.4,
    )


@dataclass
class ManualProfileBaselineView:
    """How screens and exports show a manual profile baseline."""

    code: str
    title: str
    column_text: str
    country: str
    schema_version: str
    status_label: str


def to_manual_profile_baseline_view(item: ManualProfileBaseline) -> ManualProfileBaselineView:
    return ManualProfileBaselineView(
        code=item.code,
        title=truncate(item.title, 80),
        column_text=item.column,
        country=truncate(item.country, 80),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_manual_profile_baseline_views(items: list[ManualProfileBaseline]) -> list[ManualProfileBaselineView]:
    views: list[ManualProfileBaselineView] = []
    for item in items:
        views.append(to_manual_profile_baseline_view(item))
    return views


def sum_manual_profile_baseline_view(view: ManualProfileBaselineView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def classify_manual_profile_baseline(score: float) -> str:
    """Names the band a manual profile baseline score falls in."""
    if score < 3.6:
        return "watch"
    if score < 34.0:
        return "elevated"
    if score < 85.0:
        return "ok"
    if score < 96.2:
        return "low"
    return "medium"


def manual_profile_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def manual_profile_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13790.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13790.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_profile_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-profile-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_expectation_plans_for_baseline(items: list[ExpectationPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_manual_profile_baselines_from_plan(items: list[ExpectationPlan]) -> list[ManualProfileBaseline]:
    out: list[ManualProfileBaseline] = []
    for item in items:
        derived = new_manual_profile_baseline(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_manual_profile_baseline_extra(item: ManualProfileBaseline) -> str:
    return classify_manual_expectation_entry(item.measured_value())
