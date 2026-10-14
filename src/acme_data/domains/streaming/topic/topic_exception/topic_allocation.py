"""Topic allocations: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicAllocationStatus(StrEnum):
    """Where a topic allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicAllocation:
    """A topic allocation. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    currency: str
    freshness_hours: int
    batch_size: int
    owner_id: str
    sequence: int
    dataset_id: str
    status: TopicAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicAllocationStatus) -> bool:
        match self.status:
            case TopicAllocationStatus.PROPOSED:
                match next_:
                    case TopicAllocationStatus.REJECTED:
                        return True
                return False
            case TopicAllocationStatus.APPROVED:
                match next_:
                    case TopicAllocationStatus.REJECTED:
                        return True
                return False
            case TopicAllocationStatus.REJECTED:
                match next_:
                    case TopicAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TopicAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * float(self.freshness_hours), 2)

    def copy(self) -> TopicAllocation:
        return TopicAllocation(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            currency=self.currency,
            freshness_hours=self.freshness_hours,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_allocation(code: str, title: str) -> TopicAllocation:
    """Starts a topic allocation in status proposed."""
    return TopicAllocation(
        code=code,
        title=title,
        reviewer="",
        currency="",
        freshness_hours=0,
        batch_size=0,
        owner_id="",
        sequence=0,
        dataset_id="",
        status=TopicAllocationStatus.PROPOSED,
    )


class TopicAllocationAdjuster(Protocol):
    """One step of the topic allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicAllocation, value: float) -> float: ...


@dataclass
class CapTopicAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTopicAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleTopicAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TopicAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTopicAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTopicAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTopicAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicAllocationEngine:
    """Runs the topic allocation steps in order and keeps a trace of each."""

    steps: list[TopicAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicAllocation) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[TopicAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_allocation_engine(flags: Registry) -> TopicAllocationEngine:
    return TopicAllocationEngine(
        steps=[CapTopicAllocationAdjuster(cap=17676.0), RoundingTopicAllocationAdjuster(step=1.0), TitleTopicAllocationAdjuster(factors={"west": 1.33, "east": 1.06, "online": 0.82}), PercentTopicAllocationAdjuster(percent=-3.1), FlaggedTopicAllocationAdjuster(flags=flags, flag="topic-allocation-lenient", percent=3.0), TieredTopicAllocationAdjuster(bounds=[769.0, 4107.0, 4909.0, 8531.0], rates=[0.85, 0.88, 1.09, 1.0])],
        trace=[],
        floor=4.2,
        ceiling=43327.1,
    )


@dataclass
class TopicAllocationView:
    """How screens and exports show a topic allocation."""

    code_text: str
    title: str
    reviewer: str
    currency: str
    freshness_hours: str
    batch_size: str
    owner_id: str
    sequence_text: str
    dataset_id: str
    status_label: str


def to_topic_allocation_view(item: TopicAllocation) -> TopicAllocationView:
    return TopicAllocationView(
        code_text=item.code,
        title=truncate(item.title, 64),
        reviewer=truncate(item.reviewer, 40),
        currency=truncate(item.currency, 80),
        freshness_hours=str(item.freshness_hours),
        batch_size=str(item.batch_size),
        owner_id=item.owner_id,
        sequence_text=str(item.sequence),
        dataset_id=truncate(item.dataset_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_topic_allocation_views(items: list[TopicAllocation]) -> list[TopicAllocationView]:
    views: list[TopicAllocationView] = []
    for item in items:
        views.append(to_topic_allocation_view(item))
    return views


def sum_topic_allocation_view(view: TopicAllocationView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_batch_size = int(view.batch_size)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_freshness_hours) + float(parsed_batch_size) + float(parsed_sequence)


@dataclass
class TopicAllocationReport:
    """Totals of topic allocations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_topic_allocation_report(title: str, items: list[TopicAllocation], clock: Clock) -> TopicAllocationReport:
    groups: dict[str, list[TopicAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return TopicAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_topic_allocation(score: float) -> str:
    """Names the band a topic allocation score falls in."""
    if score < 6.3:
        return "critical"
    if score < 8.8:
        return "ok"
    if score < 76.8:
        return "watch"
    return "minimal"
