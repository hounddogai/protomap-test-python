"""Global glossary term segments: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.allocation.fallback_classification_window import (
    FallbackClassificationWindow,
    fallback_classification_window_weight,
)
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalGlossaryTermSegmentStatus(StrEnum):
    """Where a global glossary term segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalGlossaryTermSegment:
    """One global glossary term segment, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    amount: float
    bytes_scanned: int
    expires_at: int
    reviewer: str
    discount: float
    status: GlobalGlossaryTermSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGlossaryTermSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalGlossaryTermSegmentStatus) -> bool:
        match self.status:
            case GlobalGlossaryTermSegmentStatus.IDLE:
                match next_:
                    case GlobalGlossaryTermSegmentStatus.WARMING | GlobalGlossaryTermSegmentStatus.STOPPED:
                        return True
                return False
            case GlobalGlossaryTermSegmentStatus.WARMING:
                match next_:
                    case GlobalGlossaryTermSegmentStatus.DRAINING | GlobalGlossaryTermSegmentStatus.STOPPED:
                        return True
                return False
            case GlobalGlossaryTermSegmentStatus.READY:
                return next_ == GlobalGlossaryTermSegmentStatus.DRAINING or next_ == GlobalGlossaryTermSegmentStatus.STOPPED
            case GlobalGlossaryTermSegmentStatus.DRAINING:
                return next_ == GlobalGlossaryTermSegmentStatus.STOPPED
        return False

    def move_to(self, next_: GlobalGlossaryTermSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global glossary term segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.expires_at) * self.margin, 2)

    def copy(self) -> GlobalGlossaryTermSegment:
        return GlobalGlossaryTermSegment(
            code=self.code,
            name=self.name,
            margin=self.margin,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            expires_at=self.expires_at,
            reviewer=self.reviewer,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_glossary_term_segment(code: str, name: str) -> GlobalGlossaryTermSegment:
    """Starts a global glossary term segment in status idle."""
    return GlobalGlossaryTermSegment(
        code=code,
        name=name,
        margin=0.0,
        amount=0.0,
        bytes_scanned=0,
        expires_at=0,
        reviewer="",
        discount=0.0,
        status=GlobalGlossaryTermSegmentStatus.IDLE,
    )


class GlobalGlossaryTermSegmentRule(Protocol):
    """A rule a global glossary term segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGlossaryTermSegment) -> list[str]: ...


@dataclass
class GlobalGlossaryTermSegmentRequiredReviewerRule:
    message: str

    def check(self, item: GlobalGlossaryTermSegment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermSegmentRequiredCodeRule:
    message: str

    def check(self, item: GlobalGlossaryTermSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermSegmentRequiredNameRule:
    message: str

    def check(self, item: GlobalGlossaryTermSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermSegmentMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlobalGlossaryTermSegment) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalGlossaryTermSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class GlobalGlossaryTermSegmentValidator:
    """Runs every rule of a global glossary term segment."""

    rules: list[GlobalGlossaryTermSegmentRule]

    def validate(self, item: GlobalGlossaryTermSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalGlossaryTermSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGlossaryTermSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_glossary_term_segment_validator() -> GlobalGlossaryTermSegmentValidator:
    return GlobalGlossaryTermSegmentValidator(
        rules=[GlobalGlossaryTermSegmentRequiredReviewerRule(message="global glossary term segment needs a value"), GlobalGlossaryTermSegmentRequiredCodeRule(message="global glossary term segment needs an entry"), GlobalGlossaryTermSegmentRequiredNameRule(message="global glossary term segment needs a value"), GlobalGlossaryTermSegmentMarginRangeRule(min=3.3, max=2401.5), GlobalGlossaryTermSegmentAllowedNameRule(allowed=["legacy", "legacy", "adaptive"])],
    )


class GlobalGlossaryTermSegmentFactor(Protocol):
    """One step of the global glossary term segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGlossaryTermSegment, value: float) -> float: ...


@dataclass
class RoundingGlobalGlossaryTermSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGlossaryTermSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalGlossaryTermSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalGlossaryTermSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalGlossaryTermSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalGlossaryTermSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalGlossaryTermSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalGlossaryTermSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalGlossaryTermSegmentAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: GlobalGlossaryTermSegment, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class GlobalGlossaryTermSegmentEngine:
    """Runs the global glossary term segment steps in order and keeps a trace of each."""

    steps: list[GlobalGlossaryTermSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalGlossaryTermSegment) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGlossaryTermSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_glossary_term_segment_engine() -> GlobalGlossaryTermSegmentEngine:
    return GlobalGlossaryTermSegmentEngine(
        steps=[RoundingGlobalGlossaryTermSegmentAdjuster(step=1.0), CapGlobalGlossaryTermSegmentAdjuster(cap=11932.0), PercentGlobalGlossaryTermSegmentAdjuster(percent=7.6), MinimumGlobalGlossaryTermSegmentAdjuster(minimum=21.9), GlobalGlossaryTermSegmentAmountOffsetAdjuster(weight=0.44)],
        trace=[],
        floor=2.2,
        ceiling=85177.7,
    )


@dataclass
class GlobalGlossaryTermSegmentView:
    """How screens and exports show a global glossary term segment."""

    code_text: str
    name_text: str
    margin: str
    amount: str
    bytes_scanned_text: str
    expires_at_text: str
    reviewer: str
    discount: str
    status_label: str


def to_global_glossary_term_segment_view(item: GlobalGlossaryTermSegment) -> GlobalGlossaryTermSegmentView:
    return GlobalGlossaryTermSegmentView(
        code_text=truncate(item.code, 40),
        name_text=truncate(item.name, 64),
        margin=format(item.margin, ".2f"),
        amount=format(item.amount, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        expires_at_text=str(item.expires_at),
        reviewer=item.reviewer,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_glossary_term_segment_views(
    items: list[GlobalGlossaryTermSegment],
) -> list[GlobalGlossaryTermSegmentView]:
    views: list[GlobalGlossaryTermSegmentView] = []
    for item in items:
        views.append(to_global_glossary_term_segment_view(item))
    return views


def sum_global_glossary_term_segment_view(view: GlobalGlossaryTermSegmentView) -> float:
    parsed_margin = float(view.margin)
    parsed_amount = float(view.amount)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_margin + parsed_amount + float(parsed_bytes_scanned)


def probe_global_glossary_term_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-glossary-term-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_glossary_term_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_glossary_term_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_classification_windows_for_segment(
    items: list[FallbackClassificationWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_glossary_term_segments_from_window(
    items: list[FallbackClassificationWindow],
) -> list[GlobalGlossaryTermSegment]:
    out: list[GlobalGlossaryTermSegment] = []
    for item in items:
        derived = new_global_glossary_term_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_global_glossary_term_segment(item: GlobalGlossaryTermSegment) -> float:
    return fallback_classification_window_weight(9, True)
