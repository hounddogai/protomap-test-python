"""Adaptive quarantine entries: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveQuarantineEntryStatus(StrEnum):
    """Where a adaptive quarantine entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveQuarantineEntry:
    """The record of a adaptive quarantine entry and its current status."""

    code: str
    label: str
    rate: float
    currency: str
    tags: list[str]
    version: int
    locale: str
    weight: float
    status: AdaptiveQuarantineEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQuarantineEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQuarantineEntryStatus) -> bool:
        match self.status:
            case AdaptiveQuarantineEntryStatus.PLANNED:
                return next_ == AdaptiveQuarantineEntryStatus.IN_PROGRESS
            case AdaptiveQuarantineEntryStatus.SCHEDULED:
                return next_ == AdaptiveQuarantineEntryStatus.COMPLETED
            case AdaptiveQuarantineEntryStatus.IN_PROGRESS:
                return next_ == AdaptiveQuarantineEntryStatus.CANCELLED
            case AdaptiveQuarantineEntryStatus.COMPLETED:
                return next_ == AdaptiveQuarantineEntryStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveQuarantineEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive quarantine entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.rate - self.weight, 2)

    def copy(self) -> AdaptiveQuarantineEntry:
        return AdaptiveQuarantineEntry(
            code=self.code,
            label=self.label,
            rate=self.rate,
            currency=self.currency,
            tags=self.tags,
            version=self.version,
            locale=self.locale,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_quarantine_entry(code: str, label: str) -> AdaptiveQuarantineEntry:
    """Starts a adaptive quarantine entry in status planned."""
    return AdaptiveQuarantineEntry(
        code=code,
        label=label,
        rate=0.0,
        currency="",
        tags=[],
        version=0,
        locale="",
        weight=0.0,
        status=AdaptiveQuarantineEntryStatus.PLANNED,
    )


class AdaptiveQuarantineEntryRule(Protocol):
    """A rule a adaptive quarantine entry must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]: ...


@dataclass
class AdaptiveQuarantineEntryCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantineEntryLocaleLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantineEntryRequiredLocaleRule:
    message: str

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQuarantineEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AdaptiveQuarantineEntryWeightRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveQuarantineEntry) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQuarantineEntryValidator:
    """Runs every rule of a adaptive quarantine entry."""

    rules: list[AdaptiveQuarantineEntryRule]

    def validate(self, item: AdaptiveQuarantineEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveQuarantineEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQuarantineEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_quarantine_entry_validator() -> AdaptiveQuarantineEntryValidator:
    return AdaptiveQuarantineEntryValidator(
        rules=[AdaptiveQuarantineEntryCodeLengthRule(max_length=255), AdaptiveQuarantineEntryLocaleLengthRule(max_length=64), AdaptiveQuarantineEntryRequiredLocaleRule(message="adaptive quarantine entry needs an entry"), AdaptiveQuarantineEntryRateRangeRule(min=0.3, max=1055.8), AdaptiveQuarantineEntryTagsLimitRule(max_count=3600, banned=["lenient"]), AdaptiveQuarantineEntryWeightRangeRule(min=5.1, max=2720.7)],
    )


class AdaptiveQuarantineEntryStep(Protocol):
    """One step of the adaptive quarantine entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float: ...


@dataclass
class MinimumAdaptiveQuarantineEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveQuarantineEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveQuarantineEntryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class LocaleAdaptiveQuarantineEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveQuarantineEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveQuarantineEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQuarantineEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveQuarantineEntryEngine:
    """Runs the adaptive quarantine entry steps in order and keeps a trace of each."""

    steps: list[AdaptiveQuarantineEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveQuarantineEntry) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[AdaptiveQuarantineEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_quarantine_entry_engine() -> AdaptiveQuarantineEntryEngine:
    return AdaptiveQuarantineEntryEngine(
        steps=[MinimumAdaptiveQuarantineEntryAdjuster(minimum=20.2), RoundingAdaptiveQuarantineEntryAdjuster(step=5.0), AdaptiveQuarantineEntryWeightOffsetAdjuster(weight=0.78), LocaleAdaptiveQuarantineEntryAdjuster(factors={"west": 1.35, "online": 1.13, "south": 1.36}), CapAdaptiveQuarantineEntryAdjuster(cap=11495.0), PercentAdaptiveQuarantineEntryAdjuster(percent=5.3)],
        trace=[],
        floor=0.5,
        ceiling=31679.1,
    )


def adaptive_quarantine_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_quarantine_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_adaptive_quarantine_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-quarantine-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
