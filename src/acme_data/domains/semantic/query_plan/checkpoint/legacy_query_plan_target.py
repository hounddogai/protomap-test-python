"""Legacy query plan targets: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.semantic.query_plan.plan_reservation.strict_query_plan_reservation import (
    StrictQueryPlanReservation,
    classify_strict_query_plan_reservation,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyQueryPlanTargetStatus(StrEnum):
    """Where a legacy query plan target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyQueryPlanTarget:
    """A legacy query plan target. Its code is unique within a tenant."""

    code: str
    name: str
    summary: str
    retries: int
    threshold: float
    currency: str
    timezone: str
    score: float
    capacity: int
    label: str
    status: LegacyQueryPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryPlanTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryPlanTargetStatus) -> bool:
        match self.status:
            case LegacyQueryPlanTargetStatus.NEW:
                return next_ == LegacyQueryPlanTargetStatus.QUEUED or next_ == LegacyQueryPlanTargetStatus.FAILED
            case LegacyQueryPlanTargetStatus.QUEUED:
                match next_:
                    case LegacyQueryPlanTargetStatus.RUNNING | LegacyQueryPlanTargetStatus.DONE:
                        return True
                return False
            case LegacyQueryPlanTargetStatus.RUNNING:
                return next_ == LegacyQueryPlanTargetStatus.FAILED
            case LegacyQueryPlanTargetStatus.DONE:
                match next_:
                    case LegacyQueryPlanTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQueryPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy query plan target'} {self.code}"

    def effective_value(self) -> float:
        return round(self.score - self.threshold, 2)

    def copy(self) -> LegacyQueryPlanTarget:
        return LegacyQueryPlanTarget(
            code=self.code,
            name=self.name,
            summary=self.summary,
            retries=self.retries,
            threshold=self.threshold,
            currency=self.currency,
            timezone=self.timezone,
            score=self.score,
            capacity=self.capacity,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_query_plan_target(code: str, name: str) -> LegacyQueryPlanTarget:
    """Starts a legacy query plan target in status new."""
    return LegacyQueryPlanTarget(
        code=code,
        name=name,
        summary="",
        retries=0,
        threshold=0.0,
        currency="",
        timezone="",
        score=0.0,
        capacity=0,
        label="",
        status=LegacyQueryPlanTargetStatus.NEW,
    )


@dataclass
class LegacyQueryPlanTargetView:
    """How screens and exports show a legacy query plan target."""

    code: str
    name_text: str
    summary: str
    retries: str
    threshold_text: str
    currency: str
    timezone: str
    score: str
    capacity: str
    label: str
    status_label: str


def to_legacy_query_plan_target_view(item: LegacyQueryPlanTarget) -> LegacyQueryPlanTargetView:
    return LegacyQueryPlanTargetView(
        code=item.code,
        name_text=item.name,
        summary=item.summary,
        retries=str(item.retries),
        threshold_text=format(item.threshold, ".2f"),
        currency=truncate(item.currency, 64),
        timezone=truncate(item.timezone, 80),
        score=format(item.score, ".2f"),
        capacity=str(item.capacity),
        label=truncate(item.label, 80),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_plan_target_views(items: list[LegacyQueryPlanTarget]) -> list[LegacyQueryPlanTargetView]:
    views: list[LegacyQueryPlanTargetView] = []
    for item in items:
        views.append(to_legacy_query_plan_target_view(item))
    return views


def sum_legacy_query_plan_target_view(view: LegacyQueryPlanTargetView) -> float:
    parsed_retries = int(view.retries)
    parsed_threshold = float(view.threshold_text)
    parsed_score = float(view.score)
    return float(parsed_retries) + parsed_threshold + parsed_score


def probe_legacy_query_plan_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-query-plan-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_query_plan_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_legacy_query_plan_target(score: float) -> str:
    """Names the band a legacy query plan target score falls in."""
    if score < 72.0:
        return "critical"
    if score < 77.0:
        return "ok"
    if score < 85.1:
        return "low"
    if score < 87.5:
        return "watch"
    return "elevated"


def summarize_strict_query_plan_reservations_for_target(
    items: list[StrictQueryPlanReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_query_plan_targets_from_reservation(
    items: list[StrictQueryPlanReservation],
) -> list[LegacyQueryPlanTarget]:
    out: list[LegacyQueryPlanTarget] = []
    for item in items:
        derived = new_legacy_query_plan_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_legacy_query_plan_target(item: LegacyQueryPlanTarget) -> str:
    return classify_strict_query_plan_reservation(item.effective_value())
