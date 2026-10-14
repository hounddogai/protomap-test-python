"""Adaptive join path entries: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveJoinPathEntryStatus(StrEnum):
    """Where a adaptive join path entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveJoinPathEntry:
    """A adaptive join path entry. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    active: bool
    created_at: int
    status: AdaptiveJoinPathEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathEntryStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathEntryStatus.REQUESTED:
                match next_:
                    case AdaptiveJoinPathEntryStatus.REVOKED:
                        return True
                return False
            case AdaptiveJoinPathEntryStatus.GRANTED:
                return next_ == AdaptiveJoinPathEntryStatus.REVOKED or next_ == AdaptiveJoinPathEntryStatus.EXPIRED
            case AdaptiveJoinPathEntryStatus.REVOKED:
                match next_:
                    case AdaptiveJoinPathEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveJoinPathEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> AdaptiveJoinPathEntry:
        return AdaptiveJoinPathEntry(
            code=self.code,
            title=self.title,
            tags=self.tags,
            active=self.active,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_join_path_entry(code: str, title: str) -> AdaptiveJoinPathEntry:
    """Starts a adaptive join path entry in status requested."""
    return AdaptiveJoinPathEntry(
        code=code,
        title=title,
        tags=[],
        active=False,
        created_at=0,
        status=AdaptiveJoinPathEntryStatus.REQUESTED,
    )


class AdaptiveJoinPathEntryRule(Protocol):
    """A rule a adaptive join path entry must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveJoinPathEntry) -> list[str]: ...


@dataclass
class AdaptiveJoinPathEntryRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveJoinPathEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveJoinPathEntryRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveJoinPathEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveJoinPathEntryCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AdaptiveJoinPathEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AdaptiveJoinPathEntryCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveJoinPathEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveJoinPathEntryValidator:
    """Runs every rule of a adaptive join path entry."""

    rules: list[AdaptiveJoinPathEntryRule]

    def validate(self, item: AdaptiveJoinPathEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveJoinPathEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveJoinPathEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_join_path_entry_validator() -> AdaptiveJoinPathEntryValidator:
    return AdaptiveJoinPathEntryValidator(
        rules=[AdaptiveJoinPathEntryRequiredTitleRule(message="adaptive join path entry needs this field"), AdaptiveJoinPathEntryRequiredCodeRule(message="adaptive join path entry needs this field"), AdaptiveJoinPathEntryCodeLengthRule(max_length=86400), AdaptiveJoinPathEntryTagsLimitRule(max_count=64, banned=["global", "weighted"]), AdaptiveJoinPathEntryCodePrefixRule(prefix="ACM")],
    )


class AdaptiveJoinPathEntryStep(Protocol):
    """One step of the adaptive join path entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveJoinPathEntry, value: float) -> float: ...


@dataclass
class MinimumAdaptiveJoinPathEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveJoinPathEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveJoinPathEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveJoinPathEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveJoinPathEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveJoinPathEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveJoinPathEntryEngine:
    """Runs the adaptive join path entry steps in order and keeps a trace of each."""

    steps: list[AdaptiveJoinPathEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveJoinPathEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveJoinPathEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_join_path_entry_engine(flags: Registry) -> AdaptiveJoinPathEntryEngine:
    return AdaptiveJoinPathEntryEngine(
        steps=[MinimumAdaptiveJoinPathEntryAdjuster(minimum=10.4), FlaggedAdaptiveJoinPathEntryAdjuster(flags=flags, flag="adaptive-join-path-entry-seasonal", percent=-1.1), RoundingAdaptiveJoinPathEntryAdjuster(step=0.25)],
        trace=[],
        floor=0.2,
        ceiling=77875.7,
    )


def adaptive_join_path_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_join_path_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_adaptive_join_path_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-join-path-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_join_path_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
