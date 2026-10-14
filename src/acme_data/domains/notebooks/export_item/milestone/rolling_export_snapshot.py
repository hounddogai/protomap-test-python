"""Rolling export snapshots: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingExportSnapshotStatus(StrEnum):
    """Where a rolling export snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingExportSnapshot:
    """The record of a rolling export snapshot and its current status."""

    code: str
    label: str
    column: str
    currency: str
    ceiling: float
    margin: float
    floor_value: float
    status: RollingExportSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExportSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingExportSnapshotStatus) -> bool:
        match self.status:
            case RollingExportSnapshotStatus.OPEN:
                match next_:
                    case RollingExportSnapshotStatus.RESOLVED | RollingExportSnapshotStatus.ARCHIVED:
                        return True
                return False
            case RollingExportSnapshotStatus.IN_REVIEW:
                match next_:
                    case RollingExportSnapshotStatus.RESOLVED | RollingExportSnapshotStatus.REOPENED:
                        return True
                return False
            case RollingExportSnapshotStatus.RESOLVED:
                return next_ == RollingExportSnapshotStatus.REOPENED
            case RollingExportSnapshotStatus.REOPENED:
                match next_:
                    case RollingExportSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingExportSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling export snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling export snapshot'} {self.code}"

    def projected_total(self) -> float:
        return round(self.margin * self.floor_value, 2)

    def copy(self) -> RollingExportSnapshot:
        return RollingExportSnapshot(
            code=self.code,
            label=self.label,
            column=self.column,
            currency=self.currency,
            ceiling=self.ceiling,
            margin=self.margin,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_export_snapshot(code: str, label: str) -> RollingExportSnapshot:
    """Starts a rolling export snapshot in status open."""
    return RollingExportSnapshot(
        code=code,
        label=label,
        column="",
        currency="",
        ceiling=0.0,
        margin=0.0,
        floor_value=0.0,
        status=RollingExportSnapshotStatus.OPEN,
    )


class RollingExportSnapshotRule(Protocol):
    """A rule a rolling export snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RollingExportSnapshot) -> list[str]: ...


@dataclass
class RollingExportSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RollingExportSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExportSnapshotRequiredColumnRule:
    message: str

    def check(self, item: RollingExportSnapshot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExportSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: RollingExportSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingExportSnapshotValidator:
    """Runs every rule of a rolling export snapshot."""

    rules: list[RollingExportSnapshotRule]

    def validate(self, item: RollingExportSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingExportSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExportSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_export_snapshot_validator() -> RollingExportSnapshotValidator:
    return RollingExportSnapshotValidator(
        rules=[RollingExportSnapshotCodeLengthRule(max_length=86400), RollingExportSnapshotRequiredColumnRule(message="rolling export snapshot needs this field"), RollingExportSnapshotCodePrefixRule(prefix="Q")],
    )


class RollingExportSnapshotFactor(Protocol):
    """One step of the rolling export snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExportSnapshot, value: float) -> float: ...


@dataclass
class PercentRollingExportSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExportSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingExportSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingExportSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRollingExportSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingExportSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelRollingExportSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingExportSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingExportSnapshotCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: RollingExportSnapshot, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RollingExportSnapshotEngine:
    """Runs the rolling export snapshot steps in order and keeps a trace of each."""

    steps: list[RollingExportSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingExportSnapshot) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingExportSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_export_snapshot_engine() -> RollingExportSnapshotEngine:
    return RollingExportSnapshotEngine(
        steps=[PercentRollingExportSnapshotAdjuster(percent=3.9), CapRollingExportSnapshotAdjuster(cap=23179.0), MinimumRollingExportSnapshotAdjuster(minimum=40.7), LabelRollingExportSnapshotAdjuster(factors={"east": 1.29}), RollingExportSnapshotCeilingOffsetAdjuster(weight=0.74)],
        trace=[],
        floor=2.9,
        ceiling=81383.6,
    )


@dataclass
class RollingExportSnapshotView:
    """How screens and exports show a rolling export snapshot."""

    code_text: str
    label: str
    column_text: str
    currency: str
    ceiling: str
    margin_text: str
    floor_value: str
    status_label: str


def to_rolling_export_snapshot_view(item: RollingExportSnapshot) -> RollingExportSnapshotView:
    return RollingExportSnapshotView(
        code_text=item.code,
        label=truncate(item.label, 80),
        column_text=truncate(item.column, 40),
        currency=truncate(item.currency, 80),
        ceiling=format(item.ceiling, ".2f"),
        margin_text=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_export_snapshot_views(items: list[RollingExportSnapshot]) -> list[RollingExportSnapshotView]:
    views: list[RollingExportSnapshotView] = []
    for item in items:
        views.append(to_rolling_export_snapshot_view(item))
    return views


def sum_rolling_export_snapshot_view(view: RollingExportSnapshotView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_margin = float(view.margin_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_ceiling + parsed_margin + parsed_floor_value


def classify_rolling_export_snapshot(score: float) -> str:
    """Names the band a rolling export snapshot score falls in."""
    if score < 1.1:
        return "medium"
    if score < 68.9:
        return "elevated"
    if score < 90.1:
        return "high"
    return "low"


def probe_rolling_export_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-export-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_export_snapshot_code(code: str) -> str:
    """Puts a rolling export snapshot code in its canonical RES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RES-"):
        return clean
    return f"RES-{clean.replace(' ', '-')}"
