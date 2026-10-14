"""Weighted notebook policies: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedNotebookPolicyStatus(StrEnum):
    """Where a weighted notebook policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedNotebookPolicy:
    """One weighted notebook policy, with what the planners need to act on it."""

    code: str
    label: str
    source: str
    maximum: float
    watermark: int
    status: WeightedNotebookPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedNotebookPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedNotebookPolicyStatus) -> bool:
        match self.status:
            case WeightedNotebookPolicyStatus.NEW:
                return next_ == WeightedNotebookPolicyStatus.FAILED
            case WeightedNotebookPolicyStatus.QUEUED:
                return next_ == WeightedNotebookPolicyStatus.DONE or next_ == WeightedNotebookPolicyStatus.FAILED
            case WeightedNotebookPolicyStatus.RUNNING:
                match next_:
                    case WeightedNotebookPolicyStatus.DONE | WeightedNotebookPolicyStatus.FAILED:
                        return True
                return False
            case WeightedNotebookPolicyStatus.DONE:
                match next_:
                    case WeightedNotebookPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedNotebookPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted notebook policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted notebook policy'} {self.code}"

    def net_total(self) -> float:
        return round(self.maximum - float(self.watermark), 2)

    def copy(self) -> WeightedNotebookPolicy:
        return WeightedNotebookPolicy(
            code=self.code,
            label=self.label,
            source=self.source,
            maximum=self.maximum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_notebook_policy(code: str, label: str) -> WeightedNotebookPolicy:
    """Starts a weighted notebook policy in status new."""
    return WeightedNotebookPolicy(
        code=code,
        label=label,
        source="",
        maximum=0.0,
        watermark=0,
        status=WeightedNotebookPolicyStatus.NEW,
    )


@dataclass
class WeightedNotebookPolicyView:
    """How screens and exports show a weighted notebook policy."""

    code_text: str
    label: str
    source: str
    maximum: str
    watermark: str
    status_label: str


def to_weighted_notebook_policy_view(item: WeightedNotebookPolicy) -> WeightedNotebookPolicyView:
    return WeightedNotebookPolicyView(
        code_text=item.code,
        label=item.label,
        source=item.source,
        maximum=format(item.maximum, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_notebook_policy_views(items: list[WeightedNotebookPolicy]) -> list[WeightedNotebookPolicyView]:
    views: list[WeightedNotebookPolicyView] = []
    for item in items:
        views.append(to_weighted_notebook_policy_view(item))
    return views


def sum_weighted_notebook_policy_view(view: WeightedNotebookPolicyView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_watermark = int(view.watermark)
    return parsed_maximum + float(parsed_watermark)


def normalize_weighted_notebook_policy_code(code: str) -> str:
    """Puts a weighted notebook policy code in its canonical WNP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WNP-"):
        return clean
    return f"WNP-{clean.replace(' ', '-')}"


def weighted_notebook_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_notebook_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_notebook_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
