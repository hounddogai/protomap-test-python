"""Sync run templates: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class SyncRunTemplateStatus(StrEnum):
    """Where a sync run template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunTemplate:
    """A sync run template. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    archived: bool
    contact_email: str
    budget: float
    floor_value: float
    dataset_id: str
    owner_team: str
    status: SyncRunTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunTemplateStatus) -> bool:
        match self.status:
            case SyncRunTemplateStatus.PROPOSED:
                return next_ == SyncRunTemplateStatus.APPROVED
            case SyncRunTemplateStatus.APPROVED:
                match next_:
                    case SyncRunTemplateStatus.REJECTED | SyncRunTemplateStatus.WITHDRAWN:
                        return True
                return False
            case SyncRunTemplateStatus.REJECTED:
                return next_ == SyncRunTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'sync run template'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.budget - self.floor_value, 2)

    def copy(self) -> SyncRunTemplate:
        return SyncRunTemplate(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            archived=self.archived,
            contact_email=self.contact_email,
            budget=self.budget,
            floor_value=self.floor_value,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_sync_run_template(code: str, label: str) -> SyncRunTemplate:
    """Starts a sync run template in status proposed."""
    return SyncRunTemplate(
        code=code,
        label=label,
        owner_id="",
        archived=False,
        contact_email="",
        budget=0.0,
        floor_value=0.0,
        dataset_id="",
        owner_team="",
        status=SyncRunTemplateStatus.PROPOSED,
    )


@dataclass
class SyncRunTemplateView:
    """How screens and exports show a sync run template."""

    code_text: str
    label_text: str
    owner_id: str
    archived_text: str
    contact_email: str
    budget: str
    floor_value: str
    dataset_id: str
    owner_team_text: str
    status_label: str


def to_sync_run_template_view(item: SyncRunTemplate) -> SyncRunTemplateView:
    return SyncRunTemplateView(
        code_text=item.code,
        label_text=item.label,
        owner_id=item.owner_id,
        archived_text=f"{item.archived}",
        contact_email=truncate(item.contact_email, 80),
        budget=format(item.budget, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        dataset_id=item.dataset_id,
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_template_views(items: list[SyncRunTemplate]) -> list[SyncRunTemplateView]:
    views: list[SyncRunTemplateView] = []
    for item in items:
        views.append(to_sync_run_template_view(item))
    return views


def sum_sync_run_template_view(view: SyncRunTemplateView) -> float:
    parsed_budget = float(view.budget)
    parsed_floor_value = float(view.floor_value)
    return parsed_budget + parsed_floor_value


def sync_run_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_sync_run_template(score: float) -> str:
    """Names the band a sync run template score falls in."""
    if score < 7.9:
        return "elevated"
    if score < 26.1:
        return "high"
    if score < 49.8:
        return "medium"
    if score < 92.1:
        return "watch"
    return "minimal"


def sync_run_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94690.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94690.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_sync_run_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
