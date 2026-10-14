"""Purpose profiles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PurposeProfileStatus(StrEnum):
    """Where a purpose profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeProfile:
    """A purpose profile as the purpose team keeps it."""

    code: str
    label: str
    summary: str
    category: str
    score: float
    pinned: bool
    status: PurposeProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeProfileStatus) -> bool:
        match self.status:
            case PurposeProfileStatus.OPEN:
                match next_:
                    case PurposeProfileStatus.REOPENED | PurposeProfileStatus.ARCHIVED:
                        return True
                return False
            case PurposeProfileStatus.IN_REVIEW:
                return next_ == PurposeProfileStatus.ARCHIVED
            case PurposeProfileStatus.RESOLVED:
                return next_ == PurposeProfileStatus.REOPENED
            case PurposeProfileStatus.REOPENED:
                match next_:
                    case PurposeProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PurposeProfile:
        return PurposeProfile(
            code=self.code,
            label=self.label,
            summary=self.summary,
            category=self.category,
            score=self.score,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_purpose_profile(code: str, label: str) -> PurposeProfile:
    """Starts a purpose profile in status open."""
    return PurposeProfile(
        code=code,
        label=label,
        summary="",
        category="",
        score=0.0,
        pinned=False,
        status=PurposeProfileStatus.OPEN,
    )


class PurposeProfileRule(Protocol):
    """A rule a purpose profile must pass. Check returns its problems, or none."""

    def check(self, item: PurposeProfile) -> list[str]: ...


@dataclass
class PurposeProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PurposeProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class PurposeProfileRequiredLabelRule:
    message: str

    def check(self, item: PurposeProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeProfileRequiredCodeRule:
    message: str

    def check(self, item: PurposeProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeProfileScoreRangeRule:
    min: float
    max: float

    def check(self, item: PurposeProfile) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeProfileValidator:
    """Runs every rule of a purpose profile."""

    rules: list[PurposeProfileRule]

    def validate(self, item: PurposeProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_profile_validator() -> PurposeProfileValidator:
    return PurposeProfileValidator(
        rules=[PurposeProfileAllowedCodeRule(allowed=["rolling", "global"]), PurposeProfileRequiredLabelRule(message="purpose profile needs a value"), PurposeProfileRequiredCodeRule(message="purpose profile needs an entry"), PurposeProfileScoreRangeRule(min=6.3, max=4749.4)],
    )


class PurposeProfileStep(Protocol):
    """One step of the purpose profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeProfile, value: float) -> float: ...


@dataclass
class FlaggedPurposeProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPurposeProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPurposeProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPurposeProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryPurposeProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PurposeProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeProfileScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PurposeProfile, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PurposeProfileEngine:
    """Runs the purpose profile steps in order and keeps a trace of each."""

    steps: list[PurposeProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeProfile) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PurposeProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_profile_engine(flags: Registry) -> PurposeProfileEngine:
    return PurposeProfileEngine(
        steps=[FlaggedPurposeProfileAdjuster(flags=flags, flag="purpose-profile-pending", percent=5.1), MinimumPurposeProfileAdjuster(minimum=21.5), TieredPurposeProfileAdjuster(bounds=[4922.0, 5118.0, 5163.0, 8647.0], rates=[0.88, 0.81, 0.97, 0.9]), CapPurposeProfileAdjuster(cap=19987.0), CategoryPurposeProfileAdjuster(factors={"east": 0.78, "retail": 0.95}), PurposeProfileScoreOffsetAdjuster(weight=1.5)],
        trace=[],
        floor=4.0,
        ceiling=90708.7,
    )


@dataclass
class PurposeProfileView:
    """How screens and exports show a purpose profile."""

    code_text: str
    label_text: str
    summary: str
    category: str
    score: str
    pinned: str
    status_label: str


def to_purpose_profile_view(item: PurposeProfile) -> PurposeProfileView:
    return PurposeProfileView(
        code_text=item.code,
        label_text=item.label,
        summary=truncate(item.summary, 120),
        category=item.category,
        score=format(item.score, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_purpose_profile_views(items: list[PurposeProfile]) -> list[PurposeProfileView]:
    views: list[PurposeProfileView] = []
    for item in items:
        views.append(to_purpose_profile_view(item))
    return views


def sum_purpose_profile_view(view: PurposeProfileView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def normalize_purpose_profile_code(code: str) -> str:
    """Puts a purpose profile code in its canonical PP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PP-"):
        return clean
    return f"PP-{clean.replace(' ', '-')}"


def purpose_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def purpose_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
