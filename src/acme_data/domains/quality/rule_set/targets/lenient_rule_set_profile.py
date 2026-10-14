"""Lenient rule set profiles: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientRuleSetProfileStatus(StrEnum):
    """Where a lenient rule set profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRuleSetProfile:
    """The record of a lenient rule set profile and its current status."""

    code: str
    label: str
    window_days: int
    floor_value: float
    drift: float
    priority: int
    status: LenientRuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRuleSetProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRuleSetProfileStatus) -> bool:
        match self.status:
            case LenientRuleSetProfileStatus.PROPOSED:
                match next_:
                    case LenientRuleSetProfileStatus.APPROVED:
                        return True
                return False
            case LenientRuleSetProfileStatus.APPROVED:
                match next_:
                    case LenientRuleSetProfileStatus.REJECTED | LenientRuleSetProfileStatus.WITHDRAWN:
                        return True
                return False
            case LenientRuleSetProfileStatus.REJECTED:
                return next_ == LenientRuleSetProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientRuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient rule set profile'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.floor_value * self.drift, 2)

    def copy(self) -> LenientRuleSetProfile:
        return LenientRuleSetProfile(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            floor_value=self.floor_value,
            drift=self.drift,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_rule_set_profile(code: str, label: str) -> LenientRuleSetProfile:
    """Starts a lenient rule set profile in status proposed."""
    return LenientRuleSetProfile(
        code=code,
        label=label,
        window_days=0,
        floor_value=0.0,
        drift=0.0,
        priority=0,
        status=LenientRuleSetProfileStatus.PROPOSED,
    )


@dataclass
class LenientRuleSetProfileView:
    """How screens and exports show a lenient rule set profile."""

    code: str
    label: str
    window_days: str
    floor_value: str
    drift: str
    priority_text: str
    status_label: str


def to_lenient_rule_set_profile_view(item: LenientRuleSetProfile) -> LenientRuleSetProfileView:
    return LenientRuleSetProfileView(
        code=truncate(item.code, 40),
        label=item.label,
        window_days=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        drift=format(item.drift, ".2f"),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rule_set_profile_views(items: list[LenientRuleSetProfile]) -> list[LenientRuleSetProfileView]:
    views: list[LenientRuleSetProfileView] = []
    for item in items:
        views.append(to_lenient_rule_set_profile_view(item))
    return views


def sum_lenient_rule_set_profile_view(view: LenientRuleSetProfileView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift)
    return float(parsed_window_days) + parsed_floor_value + parsed_drift


@dataclass
class LenientRuleSetProfileReport:
    """Totals of lenient rule set profiles by label."""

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


def build_lenient_rule_set_profile_report(
    title: str,
    items: list[LenientRuleSetProfile],
    clock: Clock,
) -> LenientRuleSetProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientRuleSetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_rule_set_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_rule_set_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11268.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11268.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_rule_set_profile(score: float) -> str:
    """Names the band a lenient rule set profile score falls in."""
    if score < 5.6:
        return "ok"
    if score < 44.3:
        return "critical"
    return "low"
