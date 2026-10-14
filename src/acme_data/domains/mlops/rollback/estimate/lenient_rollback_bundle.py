"""Lenient rollback bundles: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_draft.rollback_window import RollbackWindow, rollback_window_weight
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientRollbackBundleStatus(StrEnum):
    """Where a lenient rollback bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRollbackBundle:
    """One lenient rollback bundle, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    feature_name: str
    amount: float
    watermark: int
    duration_minutes: int
    channel: str
    status: LenientRollbackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackBundleStatus) -> bool:
        match self.status:
            case LenientRollbackBundleStatus.PROPOSED:
                match next_:
                    case LenientRollbackBundleStatus.REJECTED | LenientRollbackBundleStatus.WITHDRAWN:
                        return True
                return False
            case LenientRollbackBundleStatus.APPROVED:
                return next_ == LenientRollbackBundleStatus.REJECTED or next_ == LenientRollbackBundleStatus.WITHDRAWN
            case LenientRollbackBundleStatus.REJECTED:
                match next_:
                    case LenientRollbackBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRollbackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.watermark) * float(self.duration_minutes), 2)

    def copy(self) -> LenientRollbackBundle:
        return LenientRollbackBundle(
            code=self.code,
            label=self.label,
            title=self.title,
            feature_name=self.feature_name,
            amount=self.amount,
            watermark=self.watermark,
            duration_minutes=self.duration_minutes,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_rollback_bundle(code: str, label: str) -> LenientRollbackBundle:
    """Starts a lenient rollback bundle in status proposed."""
    return LenientRollbackBundle(
        code=code,
        label=label,
        title="",
        feature_name="",
        amount=0.0,
        watermark=0,
        duration_minutes=0,
        channel="",
        status=LenientRollbackBundleStatus.PROPOSED,
    )


class LenientRollbackBundleRule(Protocol):
    """A rule a lenient rollback bundle must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackBundle) -> list[str]: ...


@dataclass
class LenientRollbackBundleLabelLengthRule:
    max_length: int

    def check(self, item: LenientRollbackBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackBundleRequiredTitleRule:
    message: str

    def check(self, item: LenientRollbackBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRollbackBundleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackBundle) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class LenientRollbackBundleRequiredLabelRule:
    message: str

    def check(self, item: LenientRollbackBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRollbackBundleCodeLengthRule:
    max_length: int

    def check(self, item: LenientRollbackBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackBundleValidator:
    """Runs every rule of a lenient rollback bundle."""

    rules: list[LenientRollbackBundleRule]

    def validate(self, item: LenientRollbackBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRollbackBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_bundle_validator() -> LenientRollbackBundleValidator:
    return LenientRollbackBundleValidator(
        rules=[LenientRollbackBundleLabelLengthRule(max_length=86400), LenientRollbackBundleRequiredTitleRule(message="lenient rollback bundle needs an entry"), LenientRollbackBundleWatermarkRangeRule(min=80, max=255), LenientRollbackBundleRequiredLabelRule(message="lenient rollback bundle needs this field"), LenientRollbackBundleCodeLengthRule(max_length=32)],
    )


class LenientRollbackBundleModifier(Protocol):
    """One step of the lenient rollback bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRollbackBundle, value: float) -> float: ...


@dataclass
class PercentLenientRollbackBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientRollbackBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientRollbackBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientRollbackBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientRollbackBundleAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: LenientRollbackBundle, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class LenientRollbackBundleEngine:
    """Runs the lenient rollback bundle steps in order and keeps a trace of each."""

    steps: list[LenientRollbackBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientRollbackBundle) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[LenientRollbackBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_rollback_bundle_engine(flags: Registry) -> LenientRollbackBundleEngine:
    return LenientRollbackBundleEngine(
        steps=[PercentLenientRollbackBundleAdjuster(percent=20.3), FlaggedLenientRollbackBundleAdjuster(flags=flags, flag="lenient-rollback-bundle-seasonal", percent=3.9), LenientRollbackBundleAmountOffsetAdjuster(weight=0.94)],
        trace=[],
        floor=4.9,
        ceiling=33125.8,
    )


@dataclass
class LenientRollbackBundleView:
    """How screens and exports show a lenient rollback bundle."""

    code: str
    label: str
    title: str
    feature_name: str
    amount: str
    watermark: str
    duration_minutes: str
    channel: str
    status_label: str


def to_lenient_rollback_bundle_view(item: LenientRollbackBundle) -> LenientRollbackBundleView:
    return LenientRollbackBundleView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 40),
        title=item.title,
        feature_name=item.feature_name,
        amount=format(item.amount, ".2f"),
        watermark=str(item.watermark),
        duration_minutes=str(item.duration_minutes),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_rollback_bundle_views(items: list[LenientRollbackBundle]) -> list[LenientRollbackBundleView]:
    views: list[LenientRollbackBundleView] = []
    for item in items:
        views.append(to_lenient_rollback_bundle_view(item))
    return views


def sum_lenient_rollback_bundle_view(view: LenientRollbackBundleView) -> float:
    parsed_amount = float(view.amount)
    parsed_watermark = int(view.watermark)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_amount + float(parsed_watermark) + float(parsed_duration_minutes)


def classify_lenient_rollback_bundle(score: float) -> str:
    """Names the band a lenient rollback bundle score falls in."""
    if score < 3.4:
        return "low"
    if score < 5.6:
        return "medium"
    if score < 90.5:
        return "watch"
    return "elevated"


def lenient_rollback_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_rollback_windows_for_bundle(items: list[RollbackWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_lenient_rollback_bundles_from_window(items: list[RollbackWindow]) -> list[LenientRollbackBundle]:
    out: list[LenientRollbackBundle] = []
    for item in items:
        derived = new_lenient_rollback_bundle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_lenient_rollback_bundle(item: LenientRollbackBundle) -> float:
    return rollback_window_weight(6, True)
