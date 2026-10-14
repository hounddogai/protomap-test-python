"""Lenient throttle requests: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientThrottleRequestStatus(StrEnum):
    """Where a lenient throttle request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientThrottleRequest:
    """The record of a lenient throttle request and its current status."""

    code: str
    title: str
    timezone: str
    owner_team: str
    score: float
    revision: int
    external_ref: str
    feature_name: str
    status: LenientThrottleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientThrottleRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientThrottleRequestStatus) -> bool:
        match self.status:
            case LenientThrottleRequestStatus.REQUESTED:
                match next_:
                    case LenientThrottleRequestStatus.GRANTED | LenientThrottleRequestStatus.EXPIRED:
                        return True
                return False
            case LenientThrottleRequestStatus.GRANTED:
                return next_ == LenientThrottleRequestStatus.EXPIRED
            case LenientThrottleRequestStatus.REVOKED:
                match next_:
                    case LenientThrottleRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientThrottleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient throttle request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) - self.score, 2)

    def copy(self) -> LenientThrottleRequest:
        return LenientThrottleRequest(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            owner_team=self.owner_team,
            score=self.score,
            revision=self.revision,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_throttle_request(code: str, title: str) -> LenientThrottleRequest:
    """Starts a lenient throttle request in status requested."""
    return LenientThrottleRequest(
        code=code,
        title=title,
        timezone="",
        owner_team="",
        score=0.0,
        revision=0,
        external_ref="",
        feature_name="",
        status=LenientThrottleRequestStatus.REQUESTED,
    )


class LenientThrottleRequestAdjuster(Protocol):
    """One step of the lenient throttle request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientThrottleRequest, value: float) -> float: ...


@dataclass
class LenientThrottleRequestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: LenientThrottleRequest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapLenientThrottleRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientThrottleRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientThrottleRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientThrottleRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientThrottleRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientThrottleRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamLenientThrottleRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LenientThrottleRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientThrottleRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientThrottleRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientThrottleRequestEngine:
    """Runs the lenient throttle request steps in order and keeps a trace of each."""

    steps: list[LenientThrottleRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientThrottleRequest) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LenientThrottleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_throttle_request_engine() -> LenientThrottleRequestEngine:
    return LenientThrottleRequestEngine(
        steps=[LenientThrottleRequestRevisionOffsetAdjuster(weight=1.01), CapLenientThrottleRequestAdjuster(cap=31804.0), TieredLenientThrottleRequestAdjuster(bounds=[3314.0, 4896.0, 7954.0, 9522.0], rates=[0.83, 0.99, 1.2, 0.9]), RoundingLenientThrottleRequestAdjuster(step=5.0), OwnerTeamLenientThrottleRequestAdjuster(factors={"north": 1.28}), PercentLenientThrottleRequestAdjuster(percent=-6.4)],
        trace=[],
        floor=2.4,
        ceiling=35537.9,
    )


@dataclass
class LenientThrottleRequestView:
    """How screens and exports show a lenient throttle request."""

    code: str
    title: str
    timezone: str
    owner_team: str
    score_text: str
    revision: str
    external_ref: str
    feature_name: str
    status_label: str


def to_lenient_throttle_request_view(item: LenientThrottleRequest) -> LenientThrottleRequestView:
    return LenientThrottleRequestView(
        code=item.code,
        title=item.title,
        timezone=item.timezone,
        owner_team=truncate(item.owner_team, 64),
        score_text=format(item.score, ".2f"),
        revision=str(item.revision),
        external_ref=truncate(item.external_ref, 64),
        feature_name=truncate(item.feature_name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_throttle_request_views(items: list[LenientThrottleRequest]) -> list[LenientThrottleRequestView]:
    views: list[LenientThrottleRequestView] = []
    for item in items:
        views.append(to_lenient_throttle_request_view(item))
    return views


def sum_lenient_throttle_request_view(view: LenientThrottleRequestView) -> float:
    parsed_score = float(view.score_text)
    parsed_revision = int(view.revision)
    return parsed_score + float(parsed_revision)


@dataclass
class LenientThrottleRequestReport:
    """Totals of lenient throttle requests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_lenient_throttle_request_report(
    title: str,
    items: list[LenientThrottleRequest],
    clock: Clock,
) -> LenientThrottleRequestReport:
    groups: dict[str, list[LenientThrottleRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientThrottleRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return LenientThrottleRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_throttle_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_throttle_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_throttle_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
