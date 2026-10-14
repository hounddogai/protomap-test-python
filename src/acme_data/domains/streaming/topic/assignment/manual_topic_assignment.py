"""Manual topic assignments: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_audit.lenient_topic_agreement import lenient_topic_agreement_weight
from acme_data.domains.streaming.topic.topic_audit.weighted_topic_audit import WeightedTopicAudit
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualTopicAssignmentStatus(StrEnum):
    """Where a manual topic assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualTopicAssignment:
    """The record of a manual topic assignment and its current status."""

    code: str
    name: str
    drift: float
    external_ref: str
    sample_rate: float
    owner_id: str
    attempts: int
    grace_days: int
    channel: str
    status: ManualTopicAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTopicAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualTopicAssignmentStatus) -> bool:
        match self.status:
            case ManualTopicAssignmentStatus.IDLE:
                match next_:
                    case ManualTopicAssignmentStatus.WARMING | ManualTopicAssignmentStatus.STOPPED:
                        return True
                return False
            case ManualTopicAssignmentStatus.WARMING:
                match next_:
                    case ManualTopicAssignmentStatus.DRAINING | ManualTopicAssignmentStatus.STOPPED:
                        return True
                return False
            case ManualTopicAssignmentStatus.READY:
                return next_ == ManualTopicAssignmentStatus.STOPPED
            case ManualTopicAssignmentStatus.DRAINING:
                match next_:
                    case ManualTopicAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualTopicAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual topic assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) + self.sample_rate, 2)

    def copy(self) -> ManualTopicAssignment:
        return ManualTopicAssignment(
            code=self.code,
            name=self.name,
            drift=self.drift,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            attempts=self.attempts,
            grace_days=self.grace_days,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_topic_assignment(code: str, name: str) -> ManualTopicAssignment:
    """Starts a manual topic assignment in status idle."""
    return ManualTopicAssignment(
        code=code,
        name=name,
        drift=0.0,
        external_ref="",
        sample_rate=0.0,
        owner_id="",
        attempts=0,
        grace_days=0,
        channel="",
        status=ManualTopicAssignmentStatus.IDLE,
    )


class ManualTopicAssignmentRule(Protocol):
    """A rule a manual topic assignment must pass. Check returns its problems, or none."""

    def check(self, item: ManualTopicAssignment) -> list[str]: ...


@dataclass
class ManualTopicAssignmentRequiredCodeRule:
    message: str

    def check(self, item: ManualTopicAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTopicAssignmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualTopicAssignment) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTopicAssignmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualTopicAssignment) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTopicAssignmentRequiredOwnerIdRule:
    message: str

    def check(self, item: ManualTopicAssignment) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTopicAssignmentValidator:
    """Runs every rule of a manual topic assignment."""

    rules: list[ManualTopicAssignmentRule]

    def validate(self, item: ManualTopicAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualTopicAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTopicAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_topic_assignment_validator() -> ManualTopicAssignmentValidator:
    return ManualTopicAssignmentValidator(
        rules=[ManualTopicAssignmentRequiredCodeRule(message="manual topic assignment needs an entry"), ManualTopicAssignmentGraceDaysRangeRule(min=32, max=3600), ManualTopicAssignmentSampleRateRangeRule(min=1.2, max=1967.4), ManualTopicAssignmentRequiredOwnerIdRule(message="manual topic assignment needs this field")],
    )


class ManualTopicAssignmentStep(Protocol):
    """One step of the manual topic assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTopicAssignment, value: float) -> float: ...


@dataclass
class TieredManualTopicAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualTopicAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualTopicAssignmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ManualTopicAssignment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedManualTopicAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualTopicAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualTopicAssignmentEngine:
    """Runs the manual topic assignment steps in order and keeps a trace of each."""

    steps: list[ManualTopicAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualTopicAssignment) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualTopicAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_topic_assignment_engine(flags: Registry) -> ManualTopicAssignmentEngine:
    return ManualTopicAssignmentEngine(
        steps=[TieredManualTopicAssignmentAdjuster(bounds=[1748.0, 2593.0, 8812.0], rates=[1.01, 0.9, 1.01]), ManualTopicAssignmentSampleRateOffsetAdjuster(weight=1.36), FlaggedManualTopicAssignmentAdjuster(flags=flags, flag="manual-topic-assignment-tiered", percent=-6.8)],
        trace=[],
        floor=2.3,
        ceiling=19894.3,
    )


@dataclass
class ManualTopicAssignmentView:
    """How screens and exports show a manual topic assignment."""

    code: str
    name: str
    drift: str
    external_ref: str
    sample_rate: str
    owner_id: str
    attempts: str
    grace_days: str
    channel: str
    status_label: str


def to_manual_topic_assignment_view(item: ManualTopicAssignment) -> ManualTopicAssignmentView:
    return ManualTopicAssignmentView(
        code=item.code,
        name=item.name,
        drift=format(item.drift, ".2f"),
        external_ref=truncate(item.external_ref, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        owner_id=truncate(item.owner_id, 120),
        attempts=str(item.attempts),
        grace_days=str(item.grace_days),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_manual_topic_assignment_views(items: list[ManualTopicAssignment]) -> list[ManualTopicAssignmentView]:
    views: list[ManualTopicAssignmentView] = []
    for item in items:
        views.append(to_manual_topic_assignment_view(item))
    return views


def sum_manual_topic_assignment_view(view: ManualTopicAssignmentView) -> float:
    parsed_drift = float(view.drift)
    parsed_sample_rate = float(view.sample_rate)
    parsed_attempts = int(view.attempts)
    return parsed_drift + parsed_sample_rate + float(parsed_attempts)


def manual_topic_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_manual_topic_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_topic_assignment(score: float) -> str:
    """Names the band a manual topic assignment score falls in."""
    if score < 5.2:
        return "critical"
    if score < 69.4:
        return "medium"
    return "elevated"


def manual_topic_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_weighted_topic_audits_for_assignment(items: list[WeightedTopicAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_manual_topic_assignments_from_audit(items: list[WeightedTopicAudit]) -> list[ManualTopicAssignment]:
    out: list[ManualTopicAssignment] = []
    for item in items:
        derived = new_manual_topic_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_manual_topic_assignment(item: ManualTopicAssignment) -> float:
    return lenient_topic_agreement_weight(6, True)
