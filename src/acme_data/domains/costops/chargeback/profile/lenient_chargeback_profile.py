"""Lenient chargeback profiles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class LenientChargebackProfileStatus(StrEnum):
    """Where a lenient chargeback profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientChargebackProfile:
    """A lenient chargeback profile as the chargeback team keeps it."""

    code: str
    name: str
    row_count: int
    notes: str
    external_ref: str
    sequence: int
    threshold: float
    status: LenientChargebackProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientChargebackProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientChargebackProfileStatus) -> bool:
        match self.status:
            case LenientChargebackProfileStatus.PLANNED:
                match next_:
                    case LenientChargebackProfileStatus.SCHEDULED | LenientChargebackProfileStatus.IN_PROGRESS:
                        return True
                return False
            case LenientChargebackProfileStatus.SCHEDULED:
                match next_:
                    case LenientChargebackProfileStatus.IN_PROGRESS | LenientChargebackProfileStatus.COMPLETED:
                        return True
                return False
            case LenientChargebackProfileStatus.IN_PROGRESS:
                return next_ == LenientChargebackProfileStatus.CANCELLED
            case LenientChargebackProfileStatus.COMPLETED:
                match next_:
                    case LenientChargebackProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientChargebackProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient chargeback profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(self.threshold + float(self.sequence), 2)

    def copy(self) -> LenientChargebackProfile:
        return LenientChargebackProfile(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            notes=self.notes,
            external_ref=self.external_ref,
            sequence=self.sequence,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_chargeback_profile(code: str, name: str) -> LenientChargebackProfile:
    """Starts a lenient chargeback profile in status planned."""
    return LenientChargebackProfile(
        code=code,
        name=name,
        row_count=0,
        notes="",
        external_ref="",
        sequence=0,
        threshold=0.0,
        status=LenientChargebackProfileStatus.PLANNED,
    )


class LenientChargebackProfileRule(Protocol):
    """A rule a lenient chargeback profile must pass. Check returns its problems, or none."""

    def check(self, item: LenientChargebackProfile) -> list[str]: ...


@dataclass
class LenientChargebackProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientChargebackProfile) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientChargebackProfileRequiredNameRule:
    message: str

    def check(self, item: LenientChargebackProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientChargebackProfileExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientChargebackProfile) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientChargebackProfileRequiredCodeRule:
    message: str

    def check(self, item: LenientChargebackProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientChargebackProfileSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientChargebackProfile) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LenientChargebackProfileValidator:
    """Runs every rule of a lenient chargeback profile."""

    rules: list[LenientChargebackProfileRule]

    def validate(self, item: LenientChargebackProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientChargebackProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientChargebackProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_chargeback_profile_validator() -> LenientChargebackProfileValidator:
    return LenientChargebackProfileValidator(
        rules=[LenientChargebackProfileRowCountRangeRule(min=1000, max=1000), LenientChargebackProfileRequiredNameRule(message="lenient chargeback profile needs this field"), LenientChargebackProfileExternalRefLengthRule(max_length=255), LenientChargebackProfileRequiredCodeRule(message="lenient chargeback profile needs a value"), LenientChargebackProfileSequenceRangeRule(min=80, max=3600)],
    )


class LenientChargebackProfileFactor(Protocol):
    """One step of the lenient chargeback profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientChargebackProfile, value: float) -> float: ...


@dataclass
class LenientChargebackProfileSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LenientChargebackProfile, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class NameLenientChargebackProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientChargebackProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientChargebackProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientChargebackProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientChargebackProfileEngine:
    """Runs the lenient chargeback profile steps in order and keeps a trace of each."""

    steps: list[LenientChargebackProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientChargebackProfile) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LenientChargebackProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_chargeback_profile_engine() -> LenientChargebackProfileEngine:
    return LenientChargebackProfileEngine(
        steps=[LenientChargebackProfileSequenceOffsetAdjuster(weight=0.75), NameLenientChargebackProfileAdjuster(factors={"online": 1.1}), MinimumLenientChargebackProfileAdjuster(minimum=11.4)],
        trace=[],
        floor=2.1,
        ceiling=23481.6,
    )


@dataclass
class LenientChargebackProfileView:
    """How screens and exports show a lenient chargeback profile."""

    code: str
    name: str
    row_count_text: str
    notes: str
    external_ref: str
    sequence: str
    threshold: str
    status_label: str


def to_lenient_chargeback_profile_view(item: LenientChargebackProfile) -> LenientChargebackProfileView:
    return LenientChargebackProfileView(
        code=item.code,
        name=truncate(item.name, 64),
        row_count_text=str(item.row_count),
        notes=item.notes,
        external_ref=item.external_ref,
        sequence=str(item.sequence),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_chargeback_profile_views(
    items: list[LenientChargebackProfile],
) -> list[LenientChargebackProfileView]:
    views: list[LenientChargebackProfileView] = []
    for item in items:
        views.append(to_lenient_chargeback_profile_view(item))
    return views


def sum_lenient_chargeback_profile_view(view: LenientChargebackProfileView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_sequence = int(view.sequence)
    parsed_threshold = float(view.threshold)
    return float(parsed_row_count) + float(parsed_sequence) + parsed_threshold


def merge_lenient_chargeback_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_chargeback_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83479.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83479.0:
            break
        spent += amount
        accepted += 1
    return accepted
