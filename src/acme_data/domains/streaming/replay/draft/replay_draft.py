"""Replay drafts: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ReplayDraftStatus(StrEnum):
    """Where a replay draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplayDraft:
    """A replay draft as the replay team keeps it."""

    code: str
    name: str
    null_ratio: float
    checksum: str
    retries: int
    unit: str
    active: bool
    cost: float
    status: ReplayDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayDraftStatus) -> bool:
        match self.status:
            case ReplayDraftStatus.CREATED:
                return next_ == ReplayDraftStatus.RETIRED
            case ReplayDraftStatus.VALIDATED:
                return next_ == ReplayDraftStatus.PUBLISHED or next_ == ReplayDraftStatus.RETIRED
            case ReplayDraftStatus.PUBLISHED:
                match next_:
                    case ReplayDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_load(self) -> float:
        return round(self.null_ratio * float(self.retries), 2)

    def copy(self) -> ReplayDraft:
        return ReplayDraft(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            checksum=self.checksum,
            retries=self.retries,
            unit=self.unit,
            active=self.active,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_replay_draft(code: str, name: str) -> ReplayDraft:
    """Starts a replay draft in status created."""
    return ReplayDraft(
        code=code,
        name=name,
        null_ratio=0.0,
        checksum="",
        retries=0,
        unit="",
        active=False,
        cost=0.0,
        status=ReplayDraftStatus.CREATED,
    )


class ReplayDraftRule(Protocol):
    """A rule a replay draft must pass. Check returns its problems, or none."""

    def check(self, item: ReplayDraft) -> list[str]: ...


@dataclass
class ReplayDraftRequiredNameRule:
    message: str

    def check(self, item: ReplayDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayDraftRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ReplayDraft) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ReplayDraftNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ReplayDraft) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayDraftCodeLengthRule:
    max_length: int

    def check(self, item: ReplayDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayDraftRequiredChecksumRule:
    message: str

    def check(self, item: ReplayDraft) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayDraftValidator:
    """Runs every rule of a replay draft."""

    rules: list[ReplayDraftRule]

    def validate(self, item: ReplayDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_draft_validator() -> ReplayDraftValidator:
    return ReplayDraftValidator(
        rules=[ReplayDraftRequiredNameRule(message="replay draft needs a value"), ReplayDraftRetriesRangeRule(min=32, max=86400), ReplayDraftNullRatioRangeRule(min=3.1, max=3598.3), ReplayDraftCodeLengthRule(max_length=16), ReplayDraftRequiredChecksumRule(message="replay draft needs an entry")],
    )


class ReplayDraftModifier(Protocol):
    """One step of the replay draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayDraft, value: float) -> float: ...


@dataclass
class FlaggedReplayDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapReplayDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumReplayDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentReplayDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayDraftEngine:
    """Runs the replay draft steps in order and keeps a trace of each."""

    steps: list[ReplayDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayDraft) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_draft_engine(flags: Registry) -> ReplayDraftEngine:
    return ReplayDraftEngine(
        steps=[FlaggedReplayDraftAdjuster(flags=flags, flag="replay-draft-strict", percent=2.5), CapReplayDraftAdjuster(cap=25387.0), MinimumReplayDraftAdjuster(minimum=40.5), PercentReplayDraftAdjuster(percent=20.3)],
        trace=[],
        floor=1.2,
        ceiling=33951.2,
    )


@dataclass
class ReplayDraftView:
    """How screens and exports show a replay draft."""

    code_text: str
    name_text: str
    null_ratio: str
    checksum: str
    retries: str
    unit: str
    active: str
    cost: str
    status_label: str


def to_replay_draft_view(item: ReplayDraft) -> ReplayDraftView:
    return ReplayDraftView(
        code_text=item.code,
        name_text=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        checksum=item.checksum,
        retries=str(item.retries),
        unit=item.unit,
        active=f"{item.active}",
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_draft_views(items: list[ReplayDraft]) -> list[ReplayDraftView]:
    views: list[ReplayDraftView] = []
    for item in items:
        views.append(to_replay_draft_view(item))
    return views


def sum_replay_draft_view(view: ReplayDraftView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_retries = int(view.retries)
    parsed_cost = float(view.cost)
    return parsed_null_ratio + float(parsed_retries) + parsed_cost


def merge_replay_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96624.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96624.0:
            break
        spent += amount
        accepted += 1
    return accepted


def replay_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def replay_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
