"""Cursor profiles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorProfileStatus(StrEnum):
    """Where a cursor profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CursorProfile:
    """One cursor profile, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    discount: float
    category: str
    status: CursorProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CursorProfileStatus) -> bool:
        match self.status:
            case CursorProfileStatus.REQUESTED:
                return next_ == CursorProfileStatus.EXPIRED
            case CursorProfileStatus.GRANTED:
                return next_ == CursorProfileStatus.REVOKED or next_ == CursorProfileStatus.EXPIRED
            case CursorProfileStatus.REVOKED:
                match next_:
                    case CursorProfileStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> CursorProfile:
        return CursorProfile(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            discount=self.discount,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cursor_profile(code: str, label: str) -> CursorProfile:
    """Starts a cursor profile in status requested."""
    return CursorProfile(
        code=code,
        label=label,
        dataset_id="",
        discount=0.0,
        category="",
        status=CursorProfileStatus.REQUESTED,
    )


class CursorProfileRule(Protocol):
    """A rule a cursor profile must pass. Check returns its problems, or none."""

    def check(self, item: CursorProfile) -> list[str]: ...


@dataclass
class CursorProfileRequiredLabelRule:
    message: str

    def check(self, item: CursorProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorProfileDatasetIdLengthRule:
    max_length: int

    def check(self, item: CursorProfile) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorProfileRequiredCategoryRule:
    message: str

    def check(self, item: CursorProfile) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorProfileDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CursorProfile) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorProfileValidator:
    """Runs every rule of a cursor profile."""

    rules: list[CursorProfileRule]

    def validate(self, item: CursorProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_profile_validator() -> CursorProfileValidator:
    return CursorProfileValidator(
        rules=[CursorProfileRequiredLabelRule(message="cursor profile needs a value"), CursorProfileDatasetIdLengthRule(max_length=120), CursorProfileRequiredCategoryRule(message="cursor profile needs an entry"), CursorProfileDiscountRangeRule(min=4.7, max=2337.5)],
    )


class CursorProfileStep(Protocol):
    """One step of the cursor profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorProfile, value: float) -> float: ...


@dataclass
class RoundingCursorProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCursorProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryCursorProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CursorProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCursorProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorProfileDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: CursorProfile, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class FlaggedCursorProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorProfileEngine:
    """Runs the cursor profile steps in order and keeps a trace of each."""

    steps: list[CursorProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorProfile) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_profile_engine(flags: Registry) -> CursorProfileEngine:
    return CursorProfileEngine(
        steps=[RoundingCursorProfileAdjuster(step=0.5), TieredCursorProfileAdjuster(bounds=[4265.0, 5479.0, 5976.0, 7911.0], rates=[1.13, 0.89, 0.92, 0.85]), CategoryCursorProfileAdjuster(factors={"central": 1.22, "west": 0.96, "south": 1.2}), PercentCursorProfileAdjuster(percent=-11.8), CursorProfileDiscountOffsetAdjuster(weight=1.88), FlaggedCursorProfileAdjuster(flags=flags, flag="cursor-profile-strict", percent=8.5)],
        trace=[],
        floor=0.7,
        ceiling=18487.6,
    )


@dataclass
class CursorProfileView:
    """How screens and exports show a cursor profile."""

    code_text: str
    label: str
    dataset_id: str
    discount: str
    category: str
    status_label: str


def to_cursor_profile_view(item: CursorProfile) -> CursorProfileView:
    return CursorProfileView(
        code_text=truncate(item.code, 40),
        label=item.label,
        dataset_id=truncate(item.dataset_id, 80),
        discount=format(item.discount, ".2f"),
        category=truncate(item.category, 40),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_profile_views(items: list[CursorProfile]) -> list[CursorProfileView]:
    views: list[CursorProfileView] = []
    for item in items:
        views.append(to_cursor_profile_view(item))
    return views


def sum_cursor_profile_view(view: CursorProfileView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class CursorProfileReport:
    """Totals of cursor profiles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_cursor_profile_report(title: str, items: list[CursorProfile], clock: Clock) -> CursorProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CursorProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_cursor_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cursor_profile(score: float) -> str:
    """Names the band a cursor profile score falls in."""
    if score < 30.3:
        return "high"
    if score < 39.5:
        return "medium"
    if score < 69.2:
        return "elevated"
    return "low"


def cursor_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
