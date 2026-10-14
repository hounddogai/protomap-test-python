"""Default view profiles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultViewProfileStatus(StrEnum):
    """Where a default view profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultViewProfile:
    """A default view profile as the view team keeps it."""

    code: str
    title: str
    amount: float
    batch_size: int
    freshness_hours: int
    watermark: int
    model_id: str
    status: DefaultViewProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultViewProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultViewProfileStatus) -> bool:
        match self.status:
            case DefaultViewProfileStatus.PLANNED:
                match next_:
                    case DefaultViewProfileStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultViewProfileStatus.SCHEDULED:
                return next_ == DefaultViewProfileStatus.COMPLETED or next_ == DefaultViewProfileStatus.CANCELLED
            case DefaultViewProfileStatus.IN_PROGRESS:
                return next_ == DefaultViewProfileStatus.CANCELLED
            case DefaultViewProfileStatus.COMPLETED:
                match next_:
                    case DefaultViewProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultViewProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default view profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.batch_size) + self.amount, 2)

    def copy(self) -> DefaultViewProfile:
        return DefaultViewProfile(
            code=self.code,
            title=self.title,
            amount=self.amount,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_view_profile(code: str, title: str) -> DefaultViewProfile:
    """Starts a default view profile in status planned."""
    return DefaultViewProfile(
        code=code,
        title=title,
        amount=0.0,
        batch_size=0,
        freshness_hours=0,
        watermark=0,
        model_id="",
        status=DefaultViewProfileStatus.PLANNED,
    )


class DefaultViewProfileRule(Protocol):
    """A rule a default view profile must pass. Check returns its problems, or none."""

    def check(self, item: DefaultViewProfile) -> list[str]: ...


@dataclass
class DefaultViewProfileRequiredModelIdRule:
    message: str

    def check(self, item: DefaultViewProfile) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultViewProfileWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DefaultViewProfile) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultViewProfileModelIdLengthRule:
    max_length: int

    def check(self, item: DefaultViewProfile) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultViewProfileValidator:
    """Runs every rule of a default view profile."""

    rules: list[DefaultViewProfileRule]

    def validate(self, item: DefaultViewProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultViewProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultViewProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_view_profile_validator() -> DefaultViewProfileValidator:
    return DefaultViewProfileValidator(
        rules=[DefaultViewProfileRequiredModelIdRule(message="default view profile needs this field"), DefaultViewProfileWatermarkRangeRule(min=255, max=3600), DefaultViewProfileModelIdLengthRule(max_length=1000)],
    )


class DefaultViewProfileModifier(Protocol):
    """One step of the default view profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultViewProfile, value: float) -> float: ...


@dataclass
class TieredDefaultViewProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultViewProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultViewProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultViewProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultViewProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultViewProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultViewProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultViewProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultViewProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultViewProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultViewProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultViewProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultViewProfileEngine:
    """Runs the default view profile steps in order and keeps a trace of each."""

    steps: list[DefaultViewProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultViewProfile) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultViewProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_view_profile_engine(flags: Registry) -> DefaultViewProfileEngine:
    return DefaultViewProfileEngine(
        steps=[TieredDefaultViewProfileAdjuster(bounds=[517.0, 6467.0, 9376.0, 9567.0], rates=[0.84, 1.03, 1.11, 0.82]), MinimumDefaultViewProfileAdjuster(minimum=43.9), CapDefaultViewProfileAdjuster(cap=47306.0), RoundingDefaultViewProfileAdjuster(step=0.1), PercentDefaultViewProfileAdjuster(percent=3.0), FlaggedDefaultViewProfileAdjuster(flags=flags, flag="default-view-profile-seasonal", percent=6.8)],
        trace=[],
        floor=2.7,
        ceiling=82798.8,
    )


@dataclass
class DefaultViewProfileView:
    """How screens and exports show a default view profile."""

    code_text: str
    title: str
    amount: str
    batch_size_text: str
    freshness_hours_text: str
    watermark: str
    model_id: str
    status_label: str


def to_default_view_profile_view(item: DefaultViewProfile) -> DefaultViewProfileView:
    return DefaultViewProfileView(
        code_text=item.code,
        title=item.title,
        amount=format(item.amount, ".2f"),
        batch_size_text=str(item.batch_size),
        freshness_hours_text=str(item.freshness_hours),
        watermark=str(item.watermark),
        model_id=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_default_view_profile_views(items: list[DefaultViewProfile]) -> list[DefaultViewProfileView]:
    views: list[DefaultViewProfileView] = []
    for item in items:
        views.append(to_default_view_profile_view(item))
    return views


def sum_default_view_profile_view(view: DefaultViewProfileView) -> float:
    parsed_amount = float(view.amount)
    parsed_batch_size = int(view.batch_size_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_amount + float(parsed_batch_size) + float(parsed_freshness_hours)


@dataclass
class DefaultViewProfileReport:
    """Totals of default view profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_view_profile_report(
    title: str,
    items: list[DefaultViewProfile],
    clock: Clock,
) -> DefaultViewProfileReport:
    groups: dict[str, list[DefaultViewProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultViewProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return DefaultViewProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_view_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_view_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-view-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_view_profile_code(code: str) -> str:
    """Puts a default view profile code in its canonical DVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DVP-"):
        return clean
    return f"DVP-{clean.replace(' ', '-')}"


def merge_default_view_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
