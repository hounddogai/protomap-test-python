"""Strict idle cluster requests: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictIdleClusterRequestStatus(StrEnum):
    """Where a strict idle cluster request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictIdleClusterRequest:
    """One strict idle cluster request, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    tags: list[str]
    active: bool
    status: StrictIdleClusterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIdleClusterRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictIdleClusterRequestStatus) -> bool:
        match self.status:
            case StrictIdleClusterRequestStatus.PROPOSED:
                match next_:
                    case StrictIdleClusterRequestStatus.WITHDRAWN:
                        return True
                return False
            case StrictIdleClusterRequestStatus.APPROVED:
                match next_:
                    case StrictIdleClusterRequestStatus.WITHDRAWN:
                        return True
                return False
            case StrictIdleClusterRequestStatus.REJECTED:
                return next_ == StrictIdleClusterRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictIdleClusterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict idle cluster request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> StrictIdleClusterRequest:
        return StrictIdleClusterRequest(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            tags=self.tags,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_idle_cluster_request(code: str, name: str) -> StrictIdleClusterRequest:
    """Starts a strict idle cluster request in status proposed."""
    return StrictIdleClusterRequest(
        code=code,
        name=name,
        sample_rate=0.0,
        tags=[],
        active=False,
        status=StrictIdleClusterRequestStatus.PROPOSED,
    )


class StrictIdleClusterRequestStep(Protocol):
    """One step of the strict idle cluster request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictIdleClusterRequest, value: float) -> float: ...


@dataclass
class MinimumStrictIdleClusterRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictIdleClusterRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictIdleClusterRequestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: StrictIdleClusterRequest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RoundingStrictIdleClusterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictIdleClusterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictIdleClusterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictIdleClusterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictIdleClusterRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictIdleClusterRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictIdleClusterRequestEngine:
    """Runs the strict idle cluster request steps in order and keeps a trace of each."""

    steps: list[StrictIdleClusterRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictIdleClusterRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictIdleClusterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_idle_cluster_request_engine() -> StrictIdleClusterRequestEngine:
    return StrictIdleClusterRequestEngine(
        steps=[MinimumStrictIdleClusterRequestAdjuster(minimum=6.3), StrictIdleClusterRequestSampleRateOffsetAdjuster(weight=0.15), RoundingStrictIdleClusterRequestAdjuster(step=1.0), CapStrictIdleClusterRequestAdjuster(cap=11936.0), TieredStrictIdleClusterRequestAdjuster(bounds=[2059.0, 3243.0, 7583.0], rates=[1.18, 1.04, 0.97])],
        trace=[],
        floor=3.2,
        ceiling=77697.6,
    )


@dataclass
class StrictIdleClusterRequestView:
    """How screens and exports show a strict idle cluster request."""

    code_text: str
    name: str
    sample_rate: str
    active_text: str
    status_label: str


def to_strict_idle_cluster_request_view(item: StrictIdleClusterRequest) -> StrictIdleClusterRequestView:
    return StrictIdleClusterRequestView(
        code_text=item.code,
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_idle_cluster_request_views(
    items: list[StrictIdleClusterRequest],
) -> list[StrictIdleClusterRequestView]:
    views: list[StrictIdleClusterRequestView] = []
    for item in items:
        views.append(to_strict_idle_cluster_request_view(item))
    return views


def sum_strict_idle_cluster_request_view(view: StrictIdleClusterRequestView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


@dataclass
class StrictIdleClusterRequestReport:
    """Totals of strict idle cluster requests by name."""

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


def build_strict_idle_cluster_request_report(
    title: str,
    items: list[StrictIdleClusterRequest],
    clock: Clock,
) -> StrictIdleClusterRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictIdleClusterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_idle_cluster_request_code(code: str) -> str:
    """Puts a strict idle cluster request code in its canonical SICR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SICR-"):
        return clean
    return f"SICR-{clean.replace(' ', '-')}"


def strict_idle_cluster_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def strict_idle_cluster_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61835.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61835.0:
            break
        spent += amount
        accepted += 1
    return accepted
