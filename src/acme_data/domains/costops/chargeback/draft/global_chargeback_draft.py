"""Global chargeback drafts: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.threshold.legacy_budget_threshold import legacy_budget_threshold_weight
from acme_data.domains.costops.budget.threshold.seasonal_budget_score import SeasonalBudgetScore
from acme_data.domains.costops.chargeback.digest.primary_chargeback_metric import PrimaryChargebackMetric
from acme_data.domains.costops.chargeback.digest.seasonal_chargeback_assignment import (
    seasonal_chargeback_assignment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalChargebackDraftStatus(StrEnum):
    """Where a global chargeback draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalChargebackDraft:
    """The record of a global chargeback draft and its current status."""

    code: str
    label: str
    accuracy: float
    country: str
    active: bool
    ceiling: float
    status: GlobalChargebackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalChargebackDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalChargebackDraftStatus) -> bool:
        match self.status:
            case GlobalChargebackDraftStatus.IDLE:
                match next_:
                    case GlobalChargebackDraftStatus.WARMING:
                        return True
                return False
            case GlobalChargebackDraftStatus.WARMING:
                match next_:
                    case GlobalChargebackDraftStatus.READY | GlobalChargebackDraftStatus.STOPPED:
                        return True
                return False
            case GlobalChargebackDraftStatus.READY:
                return next_ == GlobalChargebackDraftStatus.DRAINING or next_ == GlobalChargebackDraftStatus.STOPPED
            case GlobalChargebackDraftStatus.DRAINING:
                match next_:
                    case GlobalChargebackDraftStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalChargebackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global chargeback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(self.ceiling + self.accuracy, 2)

    def copy(self) -> GlobalChargebackDraft:
        return GlobalChargebackDraft(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            country=self.country,
            active=self.active,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_chargeback_draft(code: str, label: str) -> GlobalChargebackDraft:
    """Starts a global chargeback draft in status idle."""
    return GlobalChargebackDraft(
        code=code,
        label=label,
        accuracy=0.0,
        country="",
        active=False,
        ceiling=0.0,
        status=GlobalChargebackDraftStatus.IDLE,
    )


class GlobalChargebackDraftRule(Protocol):
    """A rule a global chargeback draft must pass. Check returns its problems, or none."""

    def check(self, item: GlobalChargebackDraft) -> list[str]: ...


@dataclass
class GlobalChargebackDraftRequiredCountryRule:
    message: str

    def check(self, item: GlobalChargebackDraft) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackDraftCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalChargebackDraft) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class GlobalChargebackDraftRequiredLabelRule:
    message: str

    def check(self, item: GlobalChargebackDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackDraftCountryLengthRule:
    max_length: int

    def check(self, item: GlobalChargebackDraft) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalChargebackDraftAllowedCountryRule:
    allowed: list[str]

    def check(self, item: GlobalChargebackDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is out of range"]
        return []


@dataclass
class GlobalChargebackDraftActiveGuardRule:
    limit: float

    def check(self, item: GlobalChargebackDraft) -> list[str]:
        if item.active and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while active"]
        return []


@dataclass
class GlobalChargebackDraftValidator:
    """Runs every rule of a global chargeback draft."""

    rules: list[GlobalChargebackDraftRule]

    def validate(self, item: GlobalChargebackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalChargebackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalChargebackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_chargeback_draft_validator() -> GlobalChargebackDraftValidator:
    return GlobalChargebackDraftValidator(
        rules=[GlobalChargebackDraftRequiredCountryRule(message="global chargeback draft needs an entry"), GlobalChargebackDraftCeilingRangeRule(min=5.7, max=2881.7), GlobalChargebackDraftRequiredLabelRule(message="global chargeback draft needs this field"), GlobalChargebackDraftCountryLengthRule(max_length=86400), GlobalChargebackDraftAllowedCountryRule(allowed=["strict"]), GlobalChargebackDraftActiveGuardRule(limit=8.9)],
    )


class GlobalChargebackDraftModifier(Protocol):
    """One step of the global chargeback draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalChargebackDraft, value: float) -> float: ...


@dataclass
class TieredGlobalChargebackDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalChargebackDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalChargebackDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalChargebackDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalChargebackDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalChargebackDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalChargebackDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalChargebackDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalChargebackDraftEngine:
    """Runs the global chargeback draft steps in order and keeps a trace of each."""

    steps: list[GlobalChargebackDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalChargebackDraft) -> float:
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

    def evaluate_all(self, items: list[GlobalChargebackDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_chargeback_draft_engine(flags: Registry) -> GlobalChargebackDraftEngine:
    return GlobalChargebackDraftEngine(
        steps=[TieredGlobalChargebackDraftAdjuster(bounds=[6580.0, 7819.0], rates=[1.09, 0.95]), PercentGlobalChargebackDraftAdjuster(percent=-18.8), FlaggedGlobalChargebackDraftAdjuster(flags=flags, flag="global-chargeback-draft-lenient", percent=-9.8), RoundingGlobalChargebackDraftAdjuster(step=0.5)],
        trace=[],
        floor=3.2,
        ceiling=39943.2,
    )


@dataclass
class GlobalChargebackDraftView:
    """How screens and exports show a global chargeback draft."""

    code: str
    label: str
    accuracy: str
    country_text: str
    active: str
    ceiling: str
    status_label: str


def to_global_chargeback_draft_view(item: GlobalChargebackDraft) -> GlobalChargebackDraftView:
    return GlobalChargebackDraftView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 80),
        accuracy=format(item.accuracy, ".2f"),
        country_text=item.country,
        active=f"{item.active}",
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_chargeback_draft_views(items: list[GlobalChargebackDraft]) -> list[GlobalChargebackDraftView]:
    views: list[GlobalChargebackDraftView] = []
    for item in items:
        views.append(to_global_chargeback_draft_view(item))
    return views


def sum_global_chargeback_draft_view(view: GlobalChargebackDraftView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ceiling = float(view.ceiling)
    return parsed_accuracy + parsed_ceiling


@dataclass
class GlobalChargebackDraftReport:
    """Totals of global chargeback drafts by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_global_chargeback_draft_report(
    title: str,
    items: list[GlobalChargebackDraft],
    clock: Clock,
) -> GlobalChargebackDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalChargebackDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_chargeback_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-chargeback-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_chargeback_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def global_chargeback_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1756.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1756.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_chargeback_metrics_for_draft(items: list[PrimaryChargebackMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_global_chargeback_drafts_from_metric(
    items: list[PrimaryChargebackMetric],
) -> list[GlobalChargebackDraft]:
    out: list[GlobalChargebackDraft] = []
    for item in items:
        derived = new_global_chargeback_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_global_chargeback_draft(item: GlobalChargebackDraft) -> float:
    return seasonal_chargeback_assignment_weight(2, True)


def summarize_seasonal_budget_scores_for_draft(items: list[SeasonalBudgetScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_global_chargeback_drafts_from_score(items: list[SeasonalBudgetScore]) -> list[GlobalChargebackDraft]:
    out: list[GlobalChargebackDraft] = []
    for item in items:
        derived = new_global_chargeback_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_global_chargeback_draft(item: GlobalChargebackDraft) -> float:
    return legacy_budget_threshold_weight(5, True)
