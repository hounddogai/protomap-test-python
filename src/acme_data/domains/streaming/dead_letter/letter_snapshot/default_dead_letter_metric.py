"""Default dead letter metrics: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultDeadLetterMetricStatus(StrEnum):
    """Where a default dead letter metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultDeadLetterMetric:
    """The record of a default dead letter metric and its current status."""

    code: str
    label: str
    description: str
    threshold: float
    reviewer: str
    batch_size: int
    external_ref: str
    drift: float
    retries: int
    status: DefaultDeadLetterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterMetricStatus) -> bool:
        match self.status:
            case DefaultDeadLetterMetricStatus.OPEN:
                return next_ == DefaultDeadLetterMetricStatus.IN_REVIEW or next_ == DefaultDeadLetterMetricStatus.RESOLVED
            case DefaultDeadLetterMetricStatus.IN_REVIEW:
                return next_ == DefaultDeadLetterMetricStatus.REOPENED
            case DefaultDeadLetterMetricStatus.RESOLVED:
                return next_ == DefaultDeadLetterMetricStatus.REOPENED
            case DefaultDeadLetterMetricStatus.REOPENED:
                match next_:
                    case DefaultDeadLetterMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDeadLetterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.retries) - float(self.batch_size), 2)

    def copy(self) -> DefaultDeadLetterMetric:
        return DefaultDeadLetterMetric(
            code=self.code,
            label=self.label,
            description=self.description,
            threshold=self.threshold,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            external_ref=self.external_ref,
            drift=self.drift,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_dead_letter_metric(code: str, label: str) -> DefaultDeadLetterMetric:
    """Starts a default dead letter metric in status open."""
    return DefaultDeadLetterMetric(
        code=code,
        label=label,
        description="",
        threshold=0.0,
        reviewer="",
        batch_size=0,
        external_ref="",
        drift=0.0,
        retries=0,
        status=DefaultDeadLetterMetricStatus.OPEN,
    )


@dataclass
class DefaultDeadLetterMetricView:
    """How screens and exports show a default dead letter metric."""

    code: str
    label: str
    description: str
    threshold_text: str
    reviewer: str
    batch_size: str
    external_ref: str
    drift: str
    retries_text: str
    status_label: str


def to_default_dead_letter_metric_view(item: DefaultDeadLetterMetric) -> DefaultDeadLetterMetricView:
    return DefaultDeadLetterMetricView(
        code=item.code,
        label=truncate(item.label, 80),
        description=truncate(item.description, 40),
        threshold_text=format(item.threshold, ".2f"),
        reviewer=item.reviewer,
        batch_size=str(item.batch_size),
        external_ref=item.external_ref,
        drift=format(item.drift, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_default_dead_letter_metric_views(items: list[DefaultDeadLetterMetric]) -> list[DefaultDeadLetterMetricView]:
    views: list[DefaultDeadLetterMetricView] = []
    for item in items:
        views.append(to_default_dead_letter_metric_view(item))
    return views


def sum_default_dead_letter_metric_view(view: DefaultDeadLetterMetricView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_batch_size = int(view.batch_size)
    parsed_drift = float(view.drift)
    return parsed_threshold + float(parsed_batch_size) + parsed_drift


@dataclass
class DefaultDeadLetterMetricReport:
    """Totals of default dead letter metrics by label."""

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


def build_default_dead_letter_metric_report(
    title: str,
    items: list[DefaultDeadLetterMetric],
    clock: Clock,
) -> DefaultDeadLetterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultDeadLetterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_dead_letter_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-dead-letter-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_dead_letter_metric(score: float) -> str:
    """Names the band a default dead letter metric score falls in."""
    if score < 8.6:
        return "high"
    if score < 10.0:
        return "elevated"
    if score < 76.8:
        return "critical"
    return "watch"


def default_dead_letter_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def default_dead_letter_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24006.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24006.0:
            break
        spent += amount
        accepted += 1
    return accepted
