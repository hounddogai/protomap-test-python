"""Legacy analysis snapshots: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class LegacyAnalysisSnapshotStatus(StrEnum):
    """Where a legacy analysis snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyAnalysisSnapshot:
    """A legacy analysis snapshot as the analysis team keeps it."""

    code: str
    title: str
    maximum: float
    quantity: int
    notes: str
    status: LegacyAnalysisSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAnalysisSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyAnalysisSnapshotStatus) -> bool:
        match self.status:
            case LegacyAnalysisSnapshotStatus.DRAFT:
                return next_ == LegacyAnalysisSnapshotStatus.PENDING or next_ == LegacyAnalysisSnapshotStatus.CLOSED
            case LegacyAnalysisSnapshotStatus.PENDING:
                return next_ == LegacyAnalysisSnapshotStatus.SUSPENDED or next_ == LegacyAnalysisSnapshotStatus.CLOSED
            case LegacyAnalysisSnapshotStatus.ACTIVE:
                return next_ == LegacyAnalysisSnapshotStatus.SUSPENDED or next_ == LegacyAnalysisSnapshotStatus.CLOSED
            case LegacyAnalysisSnapshotStatus.SUSPENDED:
                return next_ == LegacyAnalysisSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: LegacyAnalysisSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy analysis snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(self.maximum - float(self.quantity), 2)

    def copy(self) -> LegacyAnalysisSnapshot:
        return LegacyAnalysisSnapshot(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            quantity=self.quantity,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_analysis_snapshot(code: str, title: str) -> LegacyAnalysisSnapshot:
    """Starts a legacy analysis snapshot in status draft."""
    return LegacyAnalysisSnapshot(
        code=code,
        title=title,
        maximum=0.0,
        quantity=0,
        notes="",
        status=LegacyAnalysisSnapshotStatus.DRAFT,
    )


class LegacyAnalysisSnapshotRule(Protocol):
    """A rule a legacy analysis snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAnalysisSnapshot) -> list[str]: ...


@dataclass
class LegacyAnalysisSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: LegacyAnalysisSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAnalysisSnapshotRequiredNotesRule:
    message: str

    def check(self, item: LegacyAnalysisSnapshot) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAnalysisSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: LegacyAnalysisSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyAnalysisSnapshotRequiredTitleRule:
    message: str

    def check(self, item: LegacyAnalysisSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAnalysisSnapshotValidator:
    """Runs every rule of a legacy analysis snapshot."""

    rules: list[LegacyAnalysisSnapshotRule]

    def validate(self, item: LegacyAnalysisSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAnalysisSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAnalysisSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_analysis_snapshot_validator() -> LegacyAnalysisSnapshotValidator:
    return LegacyAnalysisSnapshotValidator(
        rules=[LegacyAnalysisSnapshotCodeLengthRule(max_length=1000), LegacyAnalysisSnapshotRequiredNotesRule(message="legacy analysis snapshot needs this field"), LegacyAnalysisSnapshotCodePrefixRule(prefix="ACM"), LegacyAnalysisSnapshotRequiredTitleRule(message="legacy analysis snapshot needs an entry")],
    )


class LegacyAnalysisSnapshotAdjuster(Protocol):
    """One step of the legacy analysis snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAnalysisSnapshot, value: float) -> float: ...


@dataclass
class LegacyAnalysisSnapshotQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LegacyAnalysisSnapshot, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredLegacyAnalysisSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyAnalysisSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleLegacyAnalysisSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyAnalysisSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyAnalysisSnapshotEngine:
    """Runs the legacy analysis snapshot steps in order and keeps a trace of each."""

    steps: list[LegacyAnalysisSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyAnalysisSnapshot) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyAnalysisSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_analysis_snapshot_engine() -> LegacyAnalysisSnapshotEngine:
    return LegacyAnalysisSnapshotEngine(
        steps=[LegacyAnalysisSnapshotQuantityOffsetAdjuster(weight=1.01), TieredLegacyAnalysisSnapshotAdjuster(bounds=[4235.0, 6969.0, 7292.0, 7997.0], rates=[1.02, 0.88, 0.88, 1.07]), TitleLegacyAnalysisSnapshotAdjuster(factors={"south": 0.71, "online": 1.36})],
        trace=[],
        floor=2.6,
        ceiling=34656.6,
    )


@dataclass
class LegacyAnalysisSnapshotView:
    """How screens and exports show a legacy analysis snapshot."""

    code: str
    title: str
    maximum: str
    quantity: str
    notes: str
    status_label: str


def to_legacy_analysis_snapshot_view(item: LegacyAnalysisSnapshot) -> LegacyAnalysisSnapshotView:
    return LegacyAnalysisSnapshotView(
        code=item.code,
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        quantity=str(item.quantity),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_analysis_snapshot_views(items: list[LegacyAnalysisSnapshot]) -> list[LegacyAnalysisSnapshotView]:
    views: list[LegacyAnalysisSnapshotView] = []
    for item in items:
        views.append(to_legacy_analysis_snapshot_view(item))
    return views


def sum_legacy_analysis_snapshot_view(view: LegacyAnalysisSnapshotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_quantity = int(view.quantity)
    return parsed_maximum + float(parsed_quantity)


def legacy_analysis_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_analysis_snapshot(score: float) -> str:
    """Names the band a legacy analysis snapshot score falls in."""
    if score < 16.4:
        return "watch"
    if score < 49.7:
        return "low"
    return "minimal"
