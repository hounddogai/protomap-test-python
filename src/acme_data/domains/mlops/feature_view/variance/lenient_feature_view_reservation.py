"""Lenient feature view reservations: the record, its validation rules, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_draft.deployment_bundle import classify_deployment_bundle
from acme_data.domains.mlops.deployment.deployment_draft.deployment_reservation import DeploymentReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientFeatureViewReservationStatus(StrEnum):
    """Where a lenient feature view reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientFeatureViewReservation:
    """The record of a lenient feature view reservation and its current status."""

    code: str
    name: str
    pinned: bool
    owner_id: str
    cost: float
    column: str
    budget: float
    window_days: int
    status: LenientFeatureViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientFeatureViewReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientFeatureViewReservationStatus) -> bool:
        match self.status:
            case LenientFeatureViewReservationStatus.DRAFT:
                return next_ == LenientFeatureViewReservationStatus.ACTIVE
            case LenientFeatureViewReservationStatus.PENDING:
                match next_:
                    case LenientFeatureViewReservationStatus.SUSPENDED | LenientFeatureViewReservationStatus.CLOSED:
                        return True
                return False
            case LenientFeatureViewReservationStatus.ACTIVE:
                match next_:
                    case LenientFeatureViewReservationStatus.SUSPENDED:
                        return True
                return False
            case LenientFeatureViewReservationStatus.SUSPENDED:
                match next_:
                    case LenientFeatureViewReservationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientFeatureViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient feature view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.cost * self.budget, 2)

    def copy(self) -> LenientFeatureViewReservation:
        return LenientFeatureViewReservation(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            owner_id=self.owner_id,
            cost=self.cost,
            column=self.column,
            budget=self.budget,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_feature_view_reservation(code: str, name: str) -> LenientFeatureViewReservation:
    """Starts a lenient feature view reservation in status draft."""
    return LenientFeatureViewReservation(
        code=code,
        name=name,
        pinned=False,
        owner_id="",
        cost=0.0,
        column="",
        budget=0.0,
        window_days=0,
        status=LenientFeatureViewReservationStatus.DRAFT,
    )


class LenientFeatureViewReservationRule(Protocol):
    """A rule a lenient feature view reservation must pass. Check returns its problems, or none."""

    def check(self, item: LenientFeatureViewReservation) -> list[str]: ...


@dataclass
class LenientFeatureViewReservationCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientFeatureViewReservation) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LenientFeatureViewReservationBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LenientFeatureViewReservation) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientFeatureViewReservationRequiredOwnerIdRule:
    message: str

    def check(self, item: LenientFeatureViewReservation) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewReservationRequiredColumnRule:
    message: str

    def check(self, item: LenientFeatureViewReservation) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewReservationRequiredCodeRule:
    message: str

    def check(self, item: LenientFeatureViewReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientFeatureViewReservationValidator:
    """Runs every rule of a lenient feature view reservation."""

    rules: list[LenientFeatureViewReservationRule]

    def validate(self, item: LenientFeatureViewReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientFeatureViewReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientFeatureViewReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_feature_view_reservation_validator() -> LenientFeatureViewReservationValidator:
    return LenientFeatureViewReservationValidator(
        rules=[LenientFeatureViewReservationCostRangeRule(min=9.8, max=1681.6), LenientFeatureViewReservationBudgetRangeRule(min=2.6, max=4269.1), LenientFeatureViewReservationRequiredOwnerIdRule(message="lenient feature view reservation needs this field"), LenientFeatureViewReservationRequiredColumnRule(message="lenient feature view reservation needs an entry"), LenientFeatureViewReservationRequiredCodeRule(message="lenient feature view reservation needs this field")],
    )


@dataclass
class LenientFeatureViewReservationView:
    """How screens and exports show a lenient feature view reservation."""

    code: str
    name_text: str
    pinned_text: str
    owner_id: str
    cost: str
    column: str
    budget: str
    window_days: str
    status_label: str


def to_lenient_feature_view_reservation_view(
    item: LenientFeatureViewReservation,
) -> LenientFeatureViewReservationView:
    return LenientFeatureViewReservationView(
        code=item.code,
        name_text=item.name,
        pinned_text=f"{item.pinned}",
        owner_id=item.owner_id,
        cost=format(item.cost, ".2f"),
        column=item.column,
        budget=format(item.budget, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_feature_view_reservation_views(
    items: list[LenientFeatureViewReservation],
) -> list[LenientFeatureViewReservationView]:
    views: list[LenientFeatureViewReservationView] = []
    for item in items:
        views.append(to_lenient_feature_view_reservation_view(item))
    return views


def sum_lenient_feature_view_reservation_view(view: LenientFeatureViewReservationView) -> float:
    parsed_cost = float(view.cost)
    parsed_budget = float(view.budget)
    parsed_window_days = int(view.window_days)
    return parsed_cost + parsed_budget + float(parsed_window_days)


@dataclass
class LenientFeatureViewReservationReport:
    """Totals of lenient feature view reservations by name."""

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


def build_lenient_feature_view_reservation_report(
    title: str,
    items: list[LenientFeatureViewReservation],
    clock: Clock,
) -> LenientFeatureViewReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientFeatureViewReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_feature_view_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-feature-view-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_feature_view_reservation_code(code: str) -> str:
    """Puts a lenient feature view reservation code in its canonical LFVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LFVR-"):
        return clean
    return f"LFVR-{clean.replace(' ', '-')}"


def classify_lenient_feature_view_reservation(score: float) -> str:
    """Names the band a lenient feature view reservation score falls in."""
    if score < 3.7:
        return "low"
    if score < 43.3:
        return "ok"
    if score < 51.7:
        return "medium"
    if score < 74.4:
        return "minimal"
    return "high"


def lenient_feature_view_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40821.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40821.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_deployment_reservations_for_reservation(items: list[DeploymentReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_lenient_feature_view_reservations_from_reservation(
    items: list[DeploymentReservation],
) -> list[LenientFeatureViewReservation]:
    out: list[LenientFeatureViewReservation] = []
    for item in items:
        derived = new_lenient_feature_view_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_lenient_feature_view_reservation(item: LenientFeatureViewReservation) -> str:
    return classify_deployment_bundle(item.adjusted_exposure())
