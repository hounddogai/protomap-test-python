"""Primary metric preferences: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.text import normalize, truncate


class PrimaryMetricPreferenceStatus(StrEnum):
    """Where a primary metric preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryMetricPreference:
    """The record of a primary metric preference and its current status."""

    code: str
    name: str
    notes: str
    window_days: int
    external_ref: str
    status: PrimaryMetricPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMetricPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryMetricPreferenceStatus) -> bool:
        match self.status:
            case PrimaryMetricPreferenceStatus.PROPOSED:
                match next_:
                    case PrimaryMetricPreferenceStatus.REJECTED:
                        return True
                return False
            case PrimaryMetricPreferenceStatus.APPROVED:
                return next_ == PrimaryMetricPreferenceStatus.REJECTED
            case PrimaryMetricPreferenceStatus.REJECTED:
                match next_:
                    case PrimaryMetricPreferenceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMetricPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary metric preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> PrimaryMetricPreference:
        return PrimaryMetricPreference(
            code=self.code,
            name=self.name,
            notes=self.notes,
            window_days=self.window_days,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_metric_preference(code: str, name: str) -> PrimaryMetricPreference:
    """Starts a primary metric preference in status proposed."""
    return PrimaryMetricPreference(
        code=code,
        name=name,
        notes="",
        window_days=0,
        external_ref="",
        status=PrimaryMetricPreferenceStatus.PROPOSED,
    )


@dataclass
class PrimaryMetricPreferenceView:
    """How screens and exports show a primary metric preference."""

    code_text: str
    name: str
    notes: str
    window_days: str
    external_ref: str
    status_label: str


def to_primary_metric_preference_view(item: PrimaryMetricPreference) -> PrimaryMetricPreferenceView:
    return PrimaryMetricPreferenceView(
        code_text=item.code,
        name=truncate(item.name, 64),
        notes=item.notes,
        window_days=str(item.window_days),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_primary_metric_preference_views(items: list[PrimaryMetricPreference]) -> list[PrimaryMetricPreferenceView]:
    views: list[PrimaryMetricPreferenceView] = []
    for item in items:
        views.append(to_primary_metric_preference_view(item))
    return views


def sum_primary_metric_preference_view(view: PrimaryMetricPreferenceView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


def primary_metric_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41398.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41398.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_metric_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
