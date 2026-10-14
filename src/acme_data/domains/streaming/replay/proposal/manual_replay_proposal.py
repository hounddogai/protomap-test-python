"""Manual replay proposals: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualReplayProposalStatus(StrEnum):
    """Where a manual replay proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualReplayProposal:
    """The record of a manual replay proposal and its current status."""

    code: str
    title: str
    bytes_scanned: int
    tags: list[str]
    capacity: int
    updated_at: int
    sequence: int
    priority: int
    partition: str
    summary: str
    status: ManualReplayProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayProposalStatus) -> bool:
        match self.status:
            case ManualReplayProposalStatus.OPEN:
                match next_:
                    case ManualReplayProposalStatus.IN_REVIEW:
                        return True
                return False
            case ManualReplayProposalStatus.IN_REVIEW:
                return next_ == ManualReplayProposalStatus.RESOLVED
            case ManualReplayProposalStatus.RESOLVED:
                match next_:
                    case ManualReplayProposalStatus.REOPENED | ManualReplayProposalStatus.ARCHIVED:
                        return True
                return False
            case ManualReplayProposalStatus.REOPENED:
                return next_ == ManualReplayProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualReplayProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.sequence) + float(self.capacity), 2)

    def copy(self) -> ManualReplayProposal:
        return ManualReplayProposal(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            tags=self.tags,
            capacity=self.capacity,
            updated_at=self.updated_at,
            sequence=self.sequence,
            priority=self.priority,
            partition=self.partition,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_replay_proposal(code: str, title: str) -> ManualReplayProposal:
    """Starts a manual replay proposal in status open."""
    return ManualReplayProposal(
        code=code,
        title=title,
        bytes_scanned=0,
        tags=[],
        capacity=0,
        updated_at=0,
        sequence=0,
        priority=0,
        partition="",
        summary="",
        status=ManualReplayProposalStatus.OPEN,
    )


class ManualReplayProposalRule(Protocol):
    """A rule a manual replay proposal must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayProposal) -> list[str]: ...


@dataclass
class ManualReplayProposalRequiredCodeRule:
    message: str

    def check(self, item: ManualReplayProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayProposalTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualReplayProposal) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualReplayProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualReplayProposal) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualReplayProposalTitleLengthRule:
    max_length: int

    def check(self, item: ManualReplayProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayProposalCodeLengthRule:
    max_length: int

    def check(self, item: ManualReplayProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayProposalValidator:
    """Runs every rule of a manual replay proposal."""

    rules: list[ManualReplayProposalRule]

    def validate(self, item: ManualReplayProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualReplayProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_proposal_validator() -> ManualReplayProposalValidator:
    return ManualReplayProposalValidator(
        rules=[ManualReplayProposalRequiredCodeRule(message="manual replay proposal needs an entry"), ManualReplayProposalTagsLimitRule(max_count=255, banned=["batched"]), ManualReplayProposalSequenceRangeRule(min=120, max=255), ManualReplayProposalTitleLengthRule(max_length=86400), ManualReplayProposalCodeLengthRule(max_length=32)],
    )


class ManualReplayProposalAdjuster(Protocol):
    """One step of the manual replay proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualReplayProposal, value: float) -> float: ...


@dataclass
class TieredManualReplayProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualReplayProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumManualReplayProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualReplayProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualReplayProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualReplayProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualReplayProposalBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ManualReplayProposal, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentManualReplayProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualReplayProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualReplayProposalEngine:
    """Runs the manual replay proposal steps in order and keeps a trace of each."""

    steps: list[ManualReplayProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualReplayProposal) -> float:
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

    def evaluate_all(self, items: list[ManualReplayProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_replay_proposal_engine() -> ManualReplayProposalEngine:
    return ManualReplayProposalEngine(
        steps=[TieredManualReplayProposalAdjuster(bounds=[5264.0, 6572.0, 7386.0, 7569.0], rates=[0.81, 0.85, 1.02, 0.99]), MinimumManualReplayProposalAdjuster(minimum=46.2), RoundingManualReplayProposalAdjuster(step=5.0), ManualReplayProposalBytesScannedOffsetAdjuster(weight=0.59), PercentManualReplayProposalAdjuster(percent=-2.4)],
        trace=[],
        floor=0.5,
        ceiling=20255.8,
    )


@dataclass
class ManualReplayProposalView:
    """How screens and exports show a manual replay proposal."""

    code: str
    title_text: str
    bytes_scanned: str
    capacity: str
    updated_at: str
    sequence_text: str
    priority: str
    partition: str
    summary_text: str
    status_label: str


def to_manual_replay_proposal_view(item: ManualReplayProposal) -> ManualReplayProposalView:
    return ManualReplayProposalView(
        code=item.code,
        title_text=item.title,
        bytes_scanned=str(item.bytes_scanned),
        capacity=str(item.capacity),
        updated_at=str(item.updated_at),
        sequence_text=str(item.sequence),
        priority=str(item.priority),
        partition=item.partition,
        summary_text=truncate(item.summary, 40),
        status_label=f"{item.status}".upper(),
    )


def to_manual_replay_proposal_views(items: list[ManualReplayProposal]) -> list[ManualReplayProposalView]:
    views: list[ManualReplayProposalView] = []
    for item in items:
        views.append(to_manual_replay_proposal_view(item))
    return views


def sum_manual_replay_proposal_view(view: ManualReplayProposalView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_capacity = int(view.capacity)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_bytes_scanned) + float(parsed_capacity) + float(parsed_updated_at)


def manual_replay_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_manual_replay_proposal(score: float) -> str:
    """Names the band a manual replay proposal score falls in."""
    if score < 8.8:
        return "elevated"
    if score < 10.2:
        return "minimal"
    return "watch"


def manual_replay_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
