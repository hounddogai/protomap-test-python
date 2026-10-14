"""Rolling topic windows: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_draft.regional_consumer_lag_request import (
    classify_regional_consumer_lag_request,
)
from acme_data.domains.streaming.consumer_lag.lag_draft.seasonal_consumer_lag_draft import SeasonalConsumerLagDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingTopicWindowStatus(StrEnum):
    """Where a rolling topic window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingTopicWindow:
    """One rolling topic window, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    limit: int
    active: bool
    sequence: int
    region: str
    status: RollingTopicWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingTopicWindowStatus) -> bool:
        match self.status:
            case RollingTopicWindowStatus.IDLE:
                return next_ == RollingTopicWindowStatus.WARMING or next_ == RollingTopicWindowStatus.STOPPED
            case RollingTopicWindowStatus.WARMING:
                return next_ == RollingTopicWindowStatus.READY or next_ == RollingTopicWindowStatus.STOPPED
            case RollingTopicWindowStatus.READY:
                return next_ == RollingTopicWindowStatus.STOPPED
            case RollingTopicWindowStatus.DRAINING:
                match next_:
                    case RollingTopicWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTopicWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling topic window'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.sequence) * float(self.limit), 2)

    def copy(self) -> RollingTopicWindow:
        return RollingTopicWindow(
            code=self.code,
            name=self.name,
            visible=self.visible,
            limit=self.limit,
            active=self.active,
            sequence=self.sequence,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_topic_window(code: str, name: str) -> RollingTopicWindow:
    """Starts a rolling topic window in status idle."""
    return RollingTopicWindow(
        code=code,
        name=name,
        visible=False,
        limit=0,
        active=False,
        sequence=0,
        region="",
        status=RollingTopicWindowStatus.IDLE,
    )


class RollingTopicWindowRule(Protocol):
    """A rule a rolling topic window must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicWindow) -> list[str]: ...


@dataclass
class RollingTopicWindowNameLengthRule:
    max_length: int

    def check(self, item: RollingTopicWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicWindowRequiredRegionRule:
    message: str

    def check(self, item: RollingTopicWindow) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingTopicWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingTopicWindowValidator:
    """Runs every rule of a rolling topic window."""

    rules: list[RollingTopicWindowRule]

    def validate(self, item: RollingTopicWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTopicWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_window_validator() -> RollingTopicWindowValidator:
    return RollingTopicWindowValidator(
        rules=[RollingTopicWindowNameLengthRule(max_length=3600), RollingTopicWindowRequiredRegionRule(message="rolling topic window needs an entry"), RollingTopicWindowCodePrefixRule(prefix="OPS")],
    )


@dataclass
class RollingTopicWindowView:
    """How screens and exports show a rolling topic window."""

    code_text: str
    name: str
    visible: str
    limit: str
    active: str
    sequence: str
    region_text: str
    status_label: str


def to_rolling_topic_window_view(item: RollingTopicWindow) -> RollingTopicWindowView:
    return RollingTopicWindowView(
        code_text=item.code,
        name=item.name,
        visible=f"{item.visible}",
        limit=str(item.limit),
        active=f"{item.active}",
        sequence=str(item.sequence),
        region_text=truncate(item.region, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_topic_window_views(items: list[RollingTopicWindow]) -> list[RollingTopicWindowView]:
    views: list[RollingTopicWindowView] = []
    for item in items:
        views.append(to_rolling_topic_window_view(item))
    return views


def sum_rolling_topic_window_view(view: RollingTopicWindowView) -> float:
    parsed_limit = int(view.limit)
    parsed_sequence = int(view.sequence)
    return float(parsed_limit) + float(parsed_sequence)


@dataclass
class RollingTopicWindowReport:
    """Totals of rolling topic windows by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rolling_topic_window_report(
    title: str,
    items: list[RollingTopicWindow],
    clock: Clock,
) -> RollingTopicWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollingTopicWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_topic_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_rolling_topic_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rolling_topic_window(score: float) -> str:
    """Names the band a rolling topic window score falls in."""
    if score < 30.0:
        return "medium"
    if score < 46.9:
        return "minimal"
    if score < 81.1:
        return "low"
    return "ok"


def normalize_rolling_topic_window_code(code: str) -> str:
    """Puts a rolling topic window code in its canonical RTW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTW-"):
        return clean
    return f"RTW-{clean.replace(' ', '-')}"


def summarize_seasonal_consumer_lag_drafts_for_window(items: list[SeasonalConsumerLagDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_rolling_topic_windows_from_draft(items: list[SeasonalConsumerLagDraft]) -> list[RollingTopicWindow]:
    out: list[RollingTopicWindow] = []
    for item in items:
        derived = new_rolling_topic_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_rolling_topic_window(item: RollingTopicWindow) -> str:
    return classify_regional_consumer_lag_request(item.weighted_exposure())
