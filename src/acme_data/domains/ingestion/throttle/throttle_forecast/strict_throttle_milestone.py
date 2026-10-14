"""Strict throttle milestones: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictThrottleMilestoneStatus(StrEnum):
    """Where a strict throttle milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictThrottleMilestone:
    """A strict throttle milestone as the throttle team keeps it."""

    code: str
    title: str
    description: str
    discount: float
    owner_team: str
    schema_version: int
    revision: int
    status: StrictThrottleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictThrottleMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictThrottleMilestoneStatus) -> bool:
        match self.status:
            case StrictThrottleMilestoneStatus.DRAFT:
                match next_:
                    case StrictThrottleMilestoneStatus.PENDING | StrictThrottleMilestoneStatus.CLOSED:
                        return True
                return False
            case StrictThrottleMilestoneStatus.PENDING:
                match next_:
                    case StrictThrottleMilestoneStatus.ACTIVE | StrictThrottleMilestoneStatus.CLOSED:
                        return True
                return False
            case StrictThrottleMilestoneStatus.ACTIVE:
                match next_:
                    case StrictThrottleMilestoneStatus.SUSPENDED | StrictThrottleMilestoneStatus.CLOSED:
                        return True
                return False
            case StrictThrottleMilestoneStatus.SUSPENDED:
                match next_:
                    case StrictThrottleMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictThrottleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict throttle milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.revision) * float(self.schema_version), 2)

    def copy(self) -> StrictThrottleMilestone:
        return StrictThrottleMilestone(
            code=self.code,
            title=self.title,
            description=self.description,
            discount=self.discount,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_throttle_milestone(code: str, title: str) -> StrictThrottleMilestone:
    """Starts a strict throttle milestone in status draft."""
    return StrictThrottleMilestone(
        code=code,
        title=title,
        description="",
        discount=0.0,
        owner_team="",
        schema_version=0,
        revision=0,
        status=StrictThrottleMilestoneStatus.DRAFT,
    )


class StrictThrottleMilestoneRule(Protocol):
    """A rule a strict throttle milestone must pass. Check returns its problems, or none."""

    def check(self, item: StrictThrottleMilestone) -> list[str]: ...


@dataclass
class StrictThrottleMilestoneDescriptionLengthRule:
    max_length: int

    def check(self, item: StrictThrottleMilestone) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleMilestoneRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictThrottleMilestone) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class StrictThrottleMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: StrictThrottleMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleMilestoneValidator:
    """Runs every rule of a strict throttle milestone."""

    rules: list[StrictThrottleMilestoneRule]

    def validate(self, item: StrictThrottleMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictThrottleMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictThrottleMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_throttle_milestone_validator() -> StrictThrottleMilestoneValidator:
    return StrictThrottleMilestoneValidator(
        rules=[StrictThrottleMilestoneDescriptionLengthRule(max_length=16), StrictThrottleMilestoneRevisionRangeRule(min=1000, max=1000), StrictThrottleMilestoneTitleLengthRule(max_length=1000)],
    )


class StrictThrottleMilestoneModifier(Protocol):
    """One step of the strict throttle milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float: ...


@dataclass
class CapStrictThrottleMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamStrictThrottleMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictThrottleMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictThrottleMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictThrottleMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictThrottleMilestoneRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: StrictThrottleMilestone, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class StrictThrottleMilestoneEngine:
    """Runs the strict throttle milestone steps in order and keeps a trace of each."""

    steps: list[StrictThrottleMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictThrottleMilestone) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[StrictThrottleMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_throttle_milestone_engine(flags: Registry) -> StrictThrottleMilestoneEngine:
    return StrictThrottleMilestoneEngine(
        steps=[CapStrictThrottleMilestoneAdjuster(cap=27054.0), OwnerTeamStrictThrottleMilestoneAdjuster(factors={"south": 1.11}), PercentStrictThrottleMilestoneAdjuster(percent=-1.9), MinimumStrictThrottleMilestoneAdjuster(minimum=2.3), FlaggedStrictThrottleMilestoneAdjuster(flags=flags, flag="strict-throttle-milestone-tiered", percent=1.5), StrictThrottleMilestoneRevisionOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=2.1,
        ceiling=62589.3,
    )


@dataclass
class StrictThrottleMilestoneView:
    """How screens and exports show a strict throttle milestone."""

    code_text: str
    title_text: str
    description: str
    discount: str
    owner_team: str
    schema_version: str
    revision: str
    status_label: str


def to_strict_throttle_milestone_view(item: StrictThrottleMilestone) -> StrictThrottleMilestoneView:
    return StrictThrottleMilestoneView(
        code_text=item.code,
        title_text=item.title,
        description=item.description,
        discount=format(item.discount, ".2f"),
        owner_team=truncate(item.owner_team, 64),
        schema_version=str(item.schema_version),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_strict_throttle_milestone_views(items: list[StrictThrottleMilestone]) -> list[StrictThrottleMilestoneView]:
    views: list[StrictThrottleMilestoneView] = []
    for item in items:
        views.append(to_strict_throttle_milestone_view(item))
    return views


def sum_strict_throttle_milestone_view(view: StrictThrottleMilestoneView) -> float:
    parsed_discount = float(view.discount)
    parsed_schema_version = int(view.schema_version)
    parsed_revision = int(view.revision)
    return parsed_discount + float(parsed_schema_version) + float(parsed_revision)


def strict_throttle_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68639.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68639.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_throttle_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-throttle-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_throttle_milestone_code(code: str) -> str:
    """Puts a strict throttle milestone code in its canonical STM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STM-"):
        return clean
    return f"STM-{clean.replace(' ', '-')}"
