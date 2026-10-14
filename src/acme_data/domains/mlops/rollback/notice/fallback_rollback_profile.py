"""Fallback rollback profiles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackRollbackProfileStatus(StrEnum):
    """Where a fallback rollback profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackRollbackProfile:
    """A fallback rollback profile as the rollback team keeps it."""

    code: str
    label: str
    model_id: str
    batch_size: int
    feature_name: str
    watermark: int
    region: str
    status: FallbackRollbackProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRollbackProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackRollbackProfileStatus) -> bool:
        match self.status:
            case FallbackRollbackProfileStatus.NEW:
                match next_:
                    case FallbackRollbackProfileStatus.QUEUED | FallbackRollbackProfileStatus.RUNNING:
                        return True
                return False
            case FallbackRollbackProfileStatus.QUEUED:
                match next_:
                    case FallbackRollbackProfileStatus.RUNNING | FallbackRollbackProfileStatus.FAILED:
                        return True
                return False
            case FallbackRollbackProfileStatus.RUNNING:
                return next_ == FallbackRollbackProfileStatus.DONE or next_ == FallbackRollbackProfileStatus.FAILED
            case FallbackRollbackProfileStatus.DONE:
                return next_ == FallbackRollbackProfileStatus.FAILED
        return False

    def move_to(self, next_: FallbackRollbackProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rollback profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.watermark) - float(self.batch_size), 2)

    def copy(self) -> FallbackRollbackProfile:
        return FallbackRollbackProfile(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            batch_size=self.batch_size,
            feature_name=self.feature_name,
            watermark=self.watermark,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_rollback_profile(code: str, label: str) -> FallbackRollbackProfile:
    """Starts a fallback rollback profile in status new."""
    return FallbackRollbackProfile(
        code=code,
        label=label,
        model_id="",
        batch_size=0,
        feature_name="",
        watermark=0,
        region="",
        status=FallbackRollbackProfileStatus.NEW,
    )


class FallbackRollbackProfileRule(Protocol):
    """A rule a fallback rollback profile must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRollbackProfile) -> list[str]: ...


@dataclass
class FallbackRollbackProfileRequiredModelIdRule:
    message: str

    def check(self, item: FallbackRollbackProfile) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRollbackProfileLabelLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackProfileCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackProfileRequiredFeatureNameRule:
    message: str

    def check(self, item: FallbackRollbackProfile) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRollbackProfileCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRollbackProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRollbackProfileBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRollbackProfile) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRollbackProfileValidator:
    """Runs every rule of a fallback rollback profile."""

    rules: list[FallbackRollbackProfileRule]

    def validate(self, item: FallbackRollbackProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRollbackProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRollbackProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rollback_profile_validator() -> FallbackRollbackProfileValidator:
    return FallbackRollbackProfileValidator(
        rules=[FallbackRollbackProfileRequiredModelIdRule(message="fallback rollback profile needs this field"), FallbackRollbackProfileLabelLengthRule(max_length=32), FallbackRollbackProfileCodeLengthRule(max_length=32), FallbackRollbackProfileRequiredFeatureNameRule(message="fallback rollback profile needs this field"), FallbackRollbackProfileCodePrefixRule(prefix="ACM"), FallbackRollbackProfileBatchSizeRangeRule(min=120, max=86400)],
    )


class FallbackRollbackProfileAdjuster(Protocol):
    """One step of the fallback rollback profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRollbackProfile, value: float) -> float: ...


@dataclass
class FlaggedFallbackRollbackProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRollbackProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackRollbackProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackRollbackProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackRollbackProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRollbackProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackRollbackProfileEngine:
    """Runs the fallback rollback profile steps in order and keeps a trace of each."""

    steps: list[FallbackRollbackProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackRollbackProfile) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRollbackProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_rollback_profile_engine(flags: Registry) -> FallbackRollbackProfileEngine:
    return FallbackRollbackProfileEngine(
        steps=[FlaggedFallbackRollbackProfileAdjuster(flags=flags, flag="fallback-rollback-profile-fallback", percent=0.9), TieredFallbackRollbackProfileAdjuster(bounds=[66.0, 5812.0], rates=[0.92, 1.15]), CapFallbackRollbackProfileAdjuster(cap=9599.0)],
        trace=[],
        floor=2.9,
        ceiling=8438.1,
    )


@dataclass
class FallbackRollbackProfileView:
    """How screens and exports show a fallback rollback profile."""

    code_text: str
    label_text: str
    model_id: str
    batch_size: str
    feature_name: str
    watermark_text: str
    region: str
    status_label: str


def to_fallback_rollback_profile_view(item: FallbackRollbackProfile) -> FallbackRollbackProfileView:
    return FallbackRollbackProfileView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        model_id=item.model_id,
        batch_size=str(item.batch_size),
        feature_name=truncate(item.feature_name, 40),
        watermark_text=str(item.watermark),
        region=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rollback_profile_views(items: list[FallbackRollbackProfile]) -> list[FallbackRollbackProfileView]:
    views: list[FallbackRollbackProfileView] = []
    for item in items:
        views.append(to_fallback_rollback_profile_view(item))
    return views


def sum_fallback_rollback_profile_view(view: FallbackRollbackProfileView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_batch_size) + float(parsed_watermark)


def fallback_rollback_profile_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_rollback_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56835.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56835.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_rollback_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_rollback_profile_code(code: str) -> str:
    """Puts a fallback rollback profile code in its canonical FRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRP-"):
        return clean
    return f"FRP-{clean.replace(' ', '-')}"
