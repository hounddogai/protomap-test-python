"""View slots: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ViewSlotStatus(StrEnum):
    """Where a view slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewSlot:
    """A view slot as the view team keeps it."""

    code: str
    title: str
    tags: list[str]
    archived: bool
    accuracy: float
    bytes_scanned: int
    status: ViewSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewSlotStatus) -> bool:
        match self.status:
            case ViewSlotStatus.CREATED:
                return next_ == ViewSlotStatus.VALIDATED or next_ == ViewSlotStatus.RETIRED
            case ViewSlotStatus.VALIDATED:
                return next_ == ViewSlotStatus.PUBLISHED or next_ == ViewSlotStatus.RETIRED
            case ViewSlotStatus.PUBLISHED:
                match next_:
                    case ViewSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view slot'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.bytes_scanned) + self.accuracy, 2)

    def copy(self) -> ViewSlot:
        return ViewSlot(
            code=self.code,
            title=self.title,
            tags=self.tags,
            archived=self.archived,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_view_slot(code: str, title: str) -> ViewSlot:
    """Starts a view slot in status created."""
    return ViewSlot(
        code=code,
        title=title,
        tags=[],
        archived=False,
        accuracy=0.0,
        bytes_scanned=0,
        status=ViewSlotStatus.CREATED,
    )


class ViewSlotRule(Protocol):
    """A rule a view slot must pass. Check returns its problems, or none."""

    def check(self, item: ViewSlot) -> list[str]: ...


@dataclass
class ViewSlotRequiredTitleRule:
    message: str

    def check(self, item: ViewSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewSlotAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ViewSlot) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewSlotArchivedGuardRule:
    limit: float

    def check(self, item: ViewSlot) -> list[str]:
        if item.archived and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while archived"]
        return []


@dataclass
class ViewSlotRequiredCodeRule:
    message: str

    def check(self, item: ViewSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewSlotCodeLengthRule:
    max_length: int

    def check(self, item: ViewSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewSlotValidator:
    """Runs every rule of a view slot."""

    rules: list[ViewSlotRule]

    def validate(self, item: ViewSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_slot_validator() -> ViewSlotValidator:
    return ViewSlotValidator(
        rules=[ViewSlotRequiredTitleRule(message="view slot needs a value"), ViewSlotAccuracyRangeRule(min=7.7, max=3129.2), ViewSlotArchivedGuardRule(limit=3.4), ViewSlotRequiredCodeRule(message="view slot needs a value"), ViewSlotCodeLengthRule(max_length=32)],
    )


class ViewSlotFactor(Protocol):
    """One step of the view slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewSlot, value: float) -> float: ...


@dataclass
class MinimumViewSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentViewSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredViewSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapViewSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleViewSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ViewSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingViewSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ViewSlotEngine:
    """Runs the view slot steps in order and keeps a trace of each."""

    steps: list[ViewSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewSlot) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_slot_engine() -> ViewSlotEngine:
    return ViewSlotEngine(
        steps=[MinimumViewSlotAdjuster(minimum=12.1), PercentViewSlotAdjuster(percent=9.1), TieredViewSlotAdjuster(bounds=[2806.0, 9263.0], rates=[1.06, 0.9]), CapViewSlotAdjuster(cap=23039.0), TitleViewSlotAdjuster(factors={"east": 0.71, "online": 1.37}), RoundingViewSlotAdjuster(step=0.1)],
        trace=[],
        floor=1.2,
        ceiling=74581.5,
    )


def view_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_view_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def view_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
