"""Lenient quarantine windows: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.override_item.pending_profile_override import PendingProfileOverride
from acme_data.domains.quality.profile.override_item.regional_profile_entry import (
    normalize_regional_profile_entry_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientQuarantineWindowStatus(StrEnum):
    """Where a lenient quarantine window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientQuarantineWindow:
    """A lenient quarantine window. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    phone: str
    feature_name: str
    batch_size: int
    checksum: str
    budget: float
    status: LenientQuarantineWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQuarantineWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientQuarantineWindowStatus) -> bool:
        match self.status:
            case LenientQuarantineWindowStatus.PROPOSED:
                match next_:
                    case LenientQuarantineWindowStatus.APPROVED:
                        return True
                return False
            case LenientQuarantineWindowStatus.APPROVED:
                return next_ == LenientQuarantineWindowStatus.WITHDRAWN
            case LenientQuarantineWindowStatus.REJECTED:
                match next_:
                    case LenientQuarantineWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientQuarantineWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient quarantine window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.budget - float(self.batch_size), 2)

    def copy(self) -> LenientQuarantineWindow:
        return LenientQuarantineWindow(
            code=self.code,
            label=self.label,
            category=self.category,
            phone=self.phone,
            feature_name=self.feature_name,
            batch_size=self.batch_size,
            checksum=self.checksum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_quarantine_window(code: str, label: str) -> LenientQuarantineWindow:
    """Starts a lenient quarantine window in status proposed."""
    return LenientQuarantineWindow(
        code=code,
        label=label,
        category="",
        phone="",
        feature_name="",
        batch_size=0,
        checksum="",
        budget=0.0,
        status=LenientQuarantineWindowStatus.PROPOSED,
    )


class LenientQuarantineWindowRule(Protocol):
    """A rule a lenient quarantine window must pass. Check returns its problems, or none."""

    def check(self, item: LenientQuarantineWindow) -> list[str]: ...


@dataclass
class LenientQuarantineWindowCodePrefixRule:
    prefix: str

    def check(self, item: LenientQuarantineWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientQuarantineWindowPhoneLengthRule:
    max_length: int

    def check(self, item: LenientQuarantineWindow) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQuarantineWindowRequiredCategoryRule:
    message: str

    def check(self, item: LenientQuarantineWindow) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientQuarantineWindowValidator:
    """Runs every rule of a lenient quarantine window."""

    rules: list[LenientQuarantineWindowRule]

    def validate(self, item: LenientQuarantineWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientQuarantineWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQuarantineWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_quarantine_window_validator() -> LenientQuarantineWindowValidator:
    return LenientQuarantineWindowValidator(
        rules=[LenientQuarantineWindowCodePrefixRule(prefix="X"), LenientQuarantineWindowPhoneLengthRule(max_length=80), LenientQuarantineWindowRequiredCategoryRule(message="lenient quarantine window needs this field")],
    )


class LenientQuarantineWindowStep(Protocol):
    """One step of the lenient quarantine window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQuarantineWindow, value: float) -> float: ...


@dataclass
class LenientQuarantineWindowBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: LenientQuarantineWindow, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CategoryLenientQuarantineWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LenientQuarantineWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientQuarantineWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientQuarantineWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientQuarantineWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientQuarantineWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientQuarantineWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientQuarantineWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientQuarantineWindowEngine:
    """Runs the lenient quarantine window steps in order and keeps a trace of each."""

    steps: list[LenientQuarantineWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientQuarantineWindow) -> float:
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

    def evaluate_all(self, items: list[LenientQuarantineWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_quarantine_window_engine(flags: Registry) -> LenientQuarantineWindowEngine:
    return LenientQuarantineWindowEngine(
        steps=[LenientQuarantineWindowBatchSizeOffsetAdjuster(weight=1.52), CategoryLenientQuarantineWindowAdjuster(factors={"south": 0.95, "central": 1.32, "retail": 1.19}), TieredLenientQuarantineWindowAdjuster(bounds=[1862.0, 3169.0, 3561.0, 6905.0], rates=[0.85, 0.87, 1.01, 1.01]), FlaggedLenientQuarantineWindowAdjuster(flags=flags, flag="lenient-quarantine-window-global", percent=-6.5), PercentLenientQuarantineWindowAdjuster(percent=21.4)],
        trace=[],
        floor=3.5,
        ceiling=87281.8,
    )


def lenient_quarantine_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9752.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9752.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_quarantine_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_quarantine_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_pending_profile_overrides_for_window(items: list[PendingProfileOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_lenient_quarantine_windows_from_override(
    items: list[PendingProfileOverride],
) -> list[LenientQuarantineWindow]:
    out: list[LenientQuarantineWindow] = []
    for item in items:
        derived = new_lenient_quarantine_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_lenient_quarantine_window(item: LenientQuarantineWindow) -> str:
    return normalize_regional_profile_entry_code(item.code)
