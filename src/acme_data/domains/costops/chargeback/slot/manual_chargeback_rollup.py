"""Manual chargeback rollups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualChargebackRollupStatus(StrEnum):
    """Where a manual chargeback rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualChargebackRollup:
    """The record of a manual chargeback rollup and its current status."""

    code: str
    label: str
    row_count: int
    approved: bool
    contact_email: str
    priority: int
    attributes: dict[str, str]
    status: ManualChargebackRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackRollupStatus) -> bool:
        match self.status:
            case ManualChargebackRollupStatus.DRAFT:
                match next_:
                    case ManualChargebackRollupStatus.ACTIVE | ManualChargebackRollupStatus.SUSPENDED:
                        return True
                return False
            case ManualChargebackRollupStatus.PENDING:
                match next_:
                    case ManualChargebackRollupStatus.CLOSED:
                        return True
                return False
            case ManualChargebackRollupStatus.ACTIVE:
                return next_ == ManualChargebackRollupStatus.SUSPENDED
            case ManualChargebackRollupStatus.SUSPENDED:
                return next_ == ManualChargebackRollupStatus.CLOSED
        return False

    def move_to(self, next_: ManualChargebackRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.priority) + float(self.row_count), 2)

    def copy(self) -> ManualChargebackRollup:
        return ManualChargebackRollup(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            approved=self.approved,
            contact_email=self.contact_email,
            priority=self.priority,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_chargeback_rollup(code: str, label: str) -> ManualChargebackRollup:
    """Starts a manual chargeback rollup in status draft."""
    return ManualChargebackRollup(
        code=code,
        label=label,
        row_count=0,
        approved=False,
        contact_email="",
        priority=0,
        attributes={},
        status=ManualChargebackRollupStatus.DRAFT,
    )


class ManualChargebackRollupRule(Protocol):
    """A rule a manual chargeback rollup must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackRollup) -> list[str]: ...


@dataclass
class ManualChargebackRollupContactEmailLengthRule:
    max_length: int

    def check(self, item: ManualChargebackRollup) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackRollupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ManualChargebackRollup) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualChargebackRollupApprovedGuardRule:
    limit: int

    def check(self, item: ManualChargebackRollup) -> list[str]:
        if item.approved and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while approved"]
        return []


@dataclass
class ManualChargebackRollupRequiredCodeRule:
    message: str

    def check(self, item: ManualChargebackRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackRollupRequiredContactEmailRule:
    message: str

    def check(self, item: ManualChargebackRollup) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackRollupValidator:
    """Runs every rule of a manual chargeback rollup."""

    rules: list[ManualChargebackRollupRule]

    def validate(self, item: ManualChargebackRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualChargebackRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_rollup_validator() -> ManualChargebackRollupValidator:
    return ManualChargebackRollupValidator(
        rules=[ManualChargebackRollupContactEmailLengthRule(max_length=1000), ManualChargebackRollupRowCountRangeRule(min=120, max=1000), ManualChargebackRollupApprovedGuardRule(limit=64), ManualChargebackRollupRequiredCodeRule(message="manual chargeback rollup needs an entry"), ManualChargebackRollupRequiredContactEmailRule(message="manual chargeback rollup needs this field")],
    )


class ManualChargebackRollupModifier(Protocol):
    """One step of the manual chargeback rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualChargebackRollup, value: float) -> float: ...


@dataclass
class TieredManualChargebackRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualChargebackRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualChargebackRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualChargebackRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualChargebackRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualChargebackRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualChargebackRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualChargebackRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedManualChargebackRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualChargebackRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualChargebackRollupEngine:
    """Runs the manual chargeback rollup steps in order and keeps a trace of each."""

    steps: list[ManualChargebackRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualChargebackRollup) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualChargebackRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_chargeback_rollup_engine(flags: Registry) -> ManualChargebackRollupEngine:
    return ManualChargebackRollupEngine(
        steps=[TieredManualChargebackRollupAdjuster(bounds=[3947.0, 5437.0, 6202.0, 6508.0], rates=[0.96, 1.19, 0.91, 0.86]), RoundingManualChargebackRollupAdjuster(step=0.5), CapManualChargebackRollupAdjuster(cap=8877.0), PercentManualChargebackRollupAdjuster(percent=9.5), FlaggedManualChargebackRollupAdjuster(flags=flags, flag="manual-chargeback-rollup-strict", percent=-4.1)],
        trace=[],
        floor=0.5,
        ceiling=68948.7,
    )


@dataclass
class ManualChargebackRollupView:
    """How screens and exports show a manual chargeback rollup."""

    code: str
    label: str
    row_count: str
    approved: str
    contact_email_text: str
    priority_text: str
    status_label: str


def to_manual_chargeback_rollup_view(item: ManualChargebackRollup) -> ManualChargebackRollupView:
    return ManualChargebackRollupView(
        code=item.code,
        label=item.label,
        row_count=str(item.row_count),
        approved=f"{item.approved}",
        contact_email_text=item.contact_email,
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_manual_chargeback_rollup_views(items: list[ManualChargebackRollup]) -> list[ManualChargebackRollupView]:
    views: list[ManualChargebackRollupView] = []
    for item in items:
        views.append(to_manual_chargeback_rollup_view(item))
    return views


def sum_manual_chargeback_rollup_view(view: ManualChargebackRollupView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_priority = int(view.priority_text)
    return float(parsed_row_count) + float(parsed_priority)


def classify_manual_chargeback_rollup(score: float) -> str:
    """Names the band a manual chargeback rollup score falls in."""
    if score < 13.1:
        return "minimal"
    if score < 18.3:
        return "low"
    if score < 55.2:
        return "medium"
    return "watch"


def normalize_manual_chargeback_rollup_code(code: str) -> str:
    """Puts a manual chargeback rollup code in its canonical MCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCR-"):
        return clean
    return f"MCR-{clean.replace(' ', '-')}"


def merge_manual_chargeback_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
