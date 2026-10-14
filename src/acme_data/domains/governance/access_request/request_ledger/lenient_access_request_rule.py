"""Lenient access request rules: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class LenientAccessRequestRuleStatus(StrEnum):
    """Where a lenient access request rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientAccessRequestRule:
    """One lenient access request rule, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    margin: float
    notes: str
    sample_rate: float
    budget: float
    status: LenientAccessRequestRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAccessRequestRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientAccessRequestRuleStatus) -> bool:
        match self.status:
            case LenientAccessRequestRuleStatus.NEW:
                return next_ == LenientAccessRequestRuleStatus.RUNNING or next_ == LenientAccessRequestRuleStatus.DONE
            case LenientAccessRequestRuleStatus.QUEUED:
                match next_:
                    case LenientAccessRequestRuleStatus.RUNNING | LenientAccessRequestRuleStatus.FAILED:
                        return True
                return False
            case LenientAccessRequestRuleStatus.RUNNING:
                return next_ == LenientAccessRequestRuleStatus.FAILED
            case LenientAccessRequestRuleStatus.DONE:
                match next_:
                    case LenientAccessRequestRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAccessRequestRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient access request rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient access request rule'} {self.code}"

    def effective_total(self) -> float:
        return round(self.sample_rate * self.budget, 2)

    def copy(self) -> LenientAccessRequestRule:
        return LenientAccessRequestRule(
            code=self.code,
            name=self.name,
            channel=self.channel,
            margin=self.margin,
            notes=self.notes,
            sample_rate=self.sample_rate,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_access_request_rule(code: str, name: str) -> LenientAccessRequestRule:
    """Starts a lenient access request rule in status new."""
    return LenientAccessRequestRule(
        code=code,
        name=name,
        channel="",
        margin=0.0,
        notes="",
        sample_rate=0.0,
        budget=0.0,
        status=LenientAccessRequestRuleStatus.NEW,
    )


class LenientAccessRequestRuleFactor(Protocol):
    """One step of the lenient access request rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAccessRequestRule, value: float) -> float: ...


@dataclass
class FlaggedLenientAccessRequestRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAccessRequestRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientAccessRequestRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientAccessRequestRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientAccessRequestRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAccessRequestRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLenientAccessRequestRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAccessRequestRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientAccessRequestRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientAccessRequestRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientAccessRequestRuleEngine:
    """Runs the lenient access request rule steps in order and keeps a trace of each."""

    steps: list[LenientAccessRequestRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientAccessRequestRule) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[LenientAccessRequestRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_access_request_rule_engine(flags: Registry) -> LenientAccessRequestRuleEngine:
    return LenientAccessRequestRuleEngine(
        steps=[FlaggedLenientAccessRequestRuleAdjuster(flags=flags, flag="lenient-access-request-rule-manual", percent=3.8), TieredLenientAccessRequestRuleAdjuster(bounds=[2130.0, 6848.0, 8480.0], rates=[1.09, 1.19, 0.83]), MinimumLenientAccessRequestRuleAdjuster(minimum=45.9), PercentLenientAccessRequestRuleAdjuster(percent=-24.6), CapLenientAccessRequestRuleAdjuster(cap=36919.0)],
        trace=[],
        floor=4.2,
        ceiling=79220.1,
    )


@dataclass
class LenientAccessRequestRuleView:
    """How screens and exports show a lenient access request rule."""

    code: str
    name: str
    channel_text: str
    margin: str
    notes_text: str
    sample_rate: str
    budget: str
    status_label: str


def to_lenient_access_request_rule_view(item: LenientAccessRequestRule) -> LenientAccessRequestRuleView:
    return LenientAccessRequestRuleView(
        code=truncate(item.code, 64),
        name=item.name,
        channel_text=item.channel,
        margin=format(item.margin, ".2f"),
        notes_text=truncate(item.notes, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_access_request_rule_views(
    items: list[LenientAccessRequestRule],
) -> list[LenientAccessRequestRuleView]:
    views: list[LenientAccessRequestRuleView] = []
    for item in items:
        views.append(to_lenient_access_request_rule_view(item))
    return views


def sum_lenient_access_request_rule_view(view: LenientAccessRequestRuleView) -> float:
    parsed_margin = float(view.margin)
    parsed_sample_rate = float(view.sample_rate)
    parsed_budget = float(view.budget)
    return parsed_margin + parsed_sample_rate + parsed_budget


def merge_lenient_access_request_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_access_request_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
