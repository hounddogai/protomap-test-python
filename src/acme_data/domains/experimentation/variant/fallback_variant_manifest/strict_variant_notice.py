"""Strict variant notices: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictVariantNoticeStatus(StrEnum):
    """Where a strict variant notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictVariantNotice:
    """A strict variant notice as the variant team keeps it."""

    code: str
    title: str
    window_days: int
    name: str
    attempts: int
    currency: str
    dataset_id: str
    summary: str
    status: StrictVariantNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictVariantNoticeStatus) -> bool:
        match self.status:
            case StrictVariantNoticeStatus.PLANNED:
                match next_:
                    case StrictVariantNoticeStatus.COMPLETED:
                        return True
                return False
            case StrictVariantNoticeStatus.SCHEDULED:
                return next_ == StrictVariantNoticeStatus.IN_PROGRESS or next_ == StrictVariantNoticeStatus.COMPLETED
            case StrictVariantNoticeStatus.IN_PROGRESS:
                return next_ == StrictVariantNoticeStatus.COMPLETED or next_ == StrictVariantNoticeStatus.CANCELLED
            case StrictVariantNoticeStatus.COMPLETED:
                return next_ == StrictVariantNoticeStatus.CANCELLED
        return False

    def move_to(self, next_: StrictVariantNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.window_days) * float(self.attempts), 2)

    def copy(self) -> StrictVariantNotice:
        return StrictVariantNotice(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            name=self.name,
            attempts=self.attempts,
            currency=self.currency,
            dataset_id=self.dataset_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_variant_notice(code: str, title: str) -> StrictVariantNotice:
    """Starts a strict variant notice in status planned."""
    return StrictVariantNotice(
        code=code,
        title=title,
        window_days=0,
        name="",
        attempts=0,
        currency="",
        dataset_id="",
        summary="",
        status=StrictVariantNoticeStatus.PLANNED,
    )


class StrictVariantNoticeRule(Protocol):
    """A rule a strict variant notice must pass. Check returns its problems, or none."""

    def check(self, item: StrictVariantNotice) -> list[str]: ...


@dataclass
class StrictVariantNoticeNameLengthRule:
    max_length: int

    def check(self, item: StrictVariantNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantNoticeCodeLengthRule:
    max_length: int

    def check(self, item: StrictVariantNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantNoticeAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: StrictVariantNotice) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class StrictVariantNoticeRequiredTitleRule:
    message: str

    def check(self, item: StrictVariantNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantNoticeValidator:
    """Runs every rule of a strict variant notice."""

    rules: list[StrictVariantNoticeRule]

    def validate(self, item: StrictVariantNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictVariantNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictVariantNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_variant_notice_validator() -> StrictVariantNoticeValidator:
    return StrictVariantNoticeValidator(
        rules=[StrictVariantNoticeNameLengthRule(max_length=120), StrictVariantNoticeCodeLengthRule(max_length=32), StrictVariantNoticeAttemptsRangeRule(min=32, max=3600), StrictVariantNoticeRequiredTitleRule(message="strict variant notice needs an entry")],
    )


class StrictVariantNoticeStep(Protocol):
    """One step of the strict variant notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictVariantNotice, value: float) -> float: ...


@dataclass
class TitleStrictVariantNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictVariantNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictVariantNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictVariantNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictVariantNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictVariantNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictVariantNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictVariantNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictVariantNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictVariantNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictVariantNoticeAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: StrictVariantNotice, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class StrictVariantNoticeEngine:
    """Runs the strict variant notice steps in order and keeps a trace of each."""

    steps: list[StrictVariantNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictVariantNotice) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[StrictVariantNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_variant_notice_engine() -> StrictVariantNoticeEngine:
    return StrictVariantNoticeEngine(
        steps=[TitleStrictVariantNoticeAdjuster(factors={"south": 1.05, "central": 1.31, "online": 0.85}), TieredStrictVariantNoticeAdjuster(bounds=[156.0, 9512.0], rates=[0.93, 0.88]), CapStrictVariantNoticeAdjuster(cap=26575.0), MinimumStrictVariantNoticeAdjuster(minimum=49.7), RoundingStrictVariantNoticeAdjuster(step=0.1), StrictVariantNoticeAttemptsOffsetAdjuster(weight=0.66)],
        trace=[],
        floor=1.5,
        ceiling=87264.0,
    )


@dataclass
class StrictVariantNoticeView:
    """How screens and exports show a strict variant notice."""

    code: str
    title_text: str
    window_days: str
    name_text: str
    attempts: str
    currency: str
    dataset_id: str
    summary: str
    status_label: str


def to_strict_variant_notice_view(item: StrictVariantNotice) -> StrictVariantNoticeView:
    return StrictVariantNoticeView(
        code=item.code,
        title_text=truncate(item.title, 64),
        window_days=str(item.window_days),
        name_text=item.name,
        attempts=str(item.attempts),
        currency=item.currency,
        dataset_id=truncate(item.dataset_id, 40),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_strict_variant_notice_views(items: list[StrictVariantNotice]) -> list[StrictVariantNoticeView]:
    views: list[StrictVariantNoticeView] = []
    for item in items:
        views.append(to_strict_variant_notice_view(item))
    return views


def sum_strict_variant_notice_view(view: StrictVariantNoticeView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_attempts = int(view.attempts)
    return float(parsed_window_days) + float(parsed_attempts)


def strict_variant_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_strict_variant_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-variant-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_variant_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
