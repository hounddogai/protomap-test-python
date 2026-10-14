"""Lenient view entries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LenientViewEntryStatus(StrEnum):
    """Where a lenient view entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientViewEntry:
    """One lenient view entry, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    title: str
    margin: float
    maximum: float
    status: LenientViewEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientViewEntryStatus) -> bool:
        match self.status:
            case LenientViewEntryStatus.REQUESTED:
                match next_:
                    case LenientViewEntryStatus.GRANTED | LenientViewEntryStatus.REVOKED:
                        return True
                return False
            case LenientViewEntryStatus.GRANTED:
                return next_ == LenientViewEntryStatus.REVOKED or next_ == LenientViewEntryStatus.EXPIRED
            case LenientViewEntryStatus.REVOKED:
                return next_ == LenientViewEntryStatus.EXPIRED
        return False

    def move_to(self, next_: LenientViewEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) - self.margin, 2)

    def copy(self) -> LenientViewEntry:
        return LenientViewEntry(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            title=self.title,
            margin=self.margin,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_view_entry(code: str, name: str) -> LenientViewEntry:
    """Starts a lenient view entry in status requested."""
    return LenientViewEntry(
        code=code,
        name=name,
        schema_version=0,
        title="",
        margin=0.0,
        maximum=0.0,
        status=LenientViewEntryStatus.REQUESTED,
    )


class LenientViewEntryRule(Protocol):
    """A rule a lenient view entry must pass. Check returns its problems, or none."""

    def check(self, item: LenientViewEntry) -> list[str]: ...


@dataclass
class LenientViewEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientViewEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class LenientViewEntryMarginRangeRule:
    min: float
    max: float

    def check(self, item: LenientViewEntry) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientViewEntryNameLengthRule:
    max_length: int

    def check(self, item: LenientViewEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewEntryRequiredCodeRule:
    message: str

    def check(self, item: LenientViewEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewEntryRequiredNameRule:
    message: str

    def check(self, item: LenientViewEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewEntryTitleLengthRule:
    max_length: int

    def check(self, item: LenientViewEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewEntryValidator:
    """Runs every rule of a lenient view entry."""

    rules: list[LenientViewEntryRule]

    def validate(self, item: LenientViewEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientViewEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientViewEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_view_entry_validator() -> LenientViewEntryValidator:
    return LenientViewEntryValidator(
        rules=[LenientViewEntryAllowedTitleRule(allowed=["default"]), LenientViewEntryMarginRangeRule(min=9.0, max=2582.0), LenientViewEntryNameLengthRule(max_length=16), LenientViewEntryRequiredCodeRule(message="lenient view entry needs a value"), LenientViewEntryRequiredNameRule(message="lenient view entry needs an entry"), LenientViewEntryTitleLengthRule(max_length=3600)],
    )


class LenientViewEntryModifier(Protocol):
    """One step of the lenient view entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientViewEntry, value: float) -> float: ...


@dataclass
class MinimumLenientViewEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientViewEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameLenientViewEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientViewEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientViewEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientViewEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLenientViewEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientViewEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientViewEntryEngine:
    """Runs the lenient view entry steps in order and keeps a trace of each."""

    steps: list[LenientViewEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientViewEntry) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LenientViewEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_view_entry_engine() -> LenientViewEntryEngine:
    return LenientViewEntryEngine(
        steps=[MinimumLenientViewEntryAdjuster(minimum=34.2), NameLenientViewEntryAdjuster(factors={"retail": 1.32, "east": 0.79}), RoundingLenientViewEntryAdjuster(step=0.5), PercentLenientViewEntryAdjuster(percent=0.0)],
        trace=[],
        floor=4.3,
        ceiling=27643.7,
    )


@dataclass
class LenientViewEntryView:
    """How screens and exports show a lenient view entry."""

    code_text: str
    name_text: str
    schema_version_text: str
    title: str
    margin: str
    maximum_text: str
    status_label: str


def to_lenient_view_entry_view(item: LenientViewEntry) -> LenientViewEntryView:
    return LenientViewEntryView(
        code_text=item.code,
        name_text=item.name,
        schema_version_text=str(item.schema_version),
        title=truncate(item.title, 64),
        margin=format(item.margin, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_view_entry_views(items: list[LenientViewEntry]) -> list[LenientViewEntryView]:
    views: list[LenientViewEntryView] = []
    for item in items:
        views.append(to_lenient_view_entry_view(item))
    return views


def sum_lenient_view_entry_view(view: LenientViewEntryView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_margin = float(view.margin)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_schema_version) + parsed_margin + parsed_maximum


def lenient_view_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_view_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
