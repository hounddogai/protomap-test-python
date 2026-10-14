"""Seasonal export bundles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalExportBundleStatus(StrEnum):
    """Where a seasonal export bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalExportBundle:
    """A seasonal export bundle. Its code is unique within a tenant."""

    code: str
    label: str
    tags: list[str]
    model_id: str
    freshness_hours: int
    unit: str
    batch_size: int
    accuracy: float
    status: SeasonalExportBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportBundleStatus) -> bool:
        match self.status:
            case SeasonalExportBundleStatus.PROPOSED:
                return next_ == SeasonalExportBundleStatus.REJECTED
            case SeasonalExportBundleStatus.APPROVED:
                match next_:
                    case SeasonalExportBundleStatus.REJECTED | SeasonalExportBundleStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalExportBundleStatus.REJECTED:
                return next_ == SeasonalExportBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalExportBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.batch_size) - float(self.freshness_hours), 2)

    def copy(self) -> SeasonalExportBundle:
        return SeasonalExportBundle(
            code=self.code,
            label=self.label,
            tags=self.tags,
            model_id=self.model_id,
            freshness_hours=self.freshness_hours,
            unit=self.unit,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_export_bundle(code: str, label: str) -> SeasonalExportBundle:
    """Starts a seasonal export bundle in status proposed."""
    return SeasonalExportBundle(
        code=code,
        label=label,
        tags=[],
        model_id="",
        freshness_hours=0,
        unit="",
        batch_size=0,
        accuracy=0.0,
        status=SeasonalExportBundleStatus.PROPOSED,
    )


class SeasonalExportBundleRule(Protocol):
    """A rule a seasonal export bundle must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportBundle) -> list[str]: ...


@dataclass
class SeasonalExportBundleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExportBundle) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExportBundleRequiredUnitRule:
    message: str

    def check(self, item: SeasonalExportBundle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportBundleRequiredModelIdRule:
    message: str

    def check(self, item: SeasonalExportBundle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportBundleCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalExportBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalExportBundleValidator:
    """Runs every rule of a seasonal export bundle."""

    rules: list[SeasonalExportBundleRule]

    def validate(self, item: SeasonalExportBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExportBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_bundle_validator() -> SeasonalExportBundleValidator:
    return SeasonalExportBundleValidator(
        rules=[SeasonalExportBundleFreshnessHoursRangeRule(min=64, max=1000), SeasonalExportBundleRequiredUnitRule(message="seasonal export bundle needs an entry"), SeasonalExportBundleRequiredModelIdRule(message="seasonal export bundle needs a value"), SeasonalExportBundleCodePrefixRule(prefix="ACM")],
    )


class SeasonalExportBundleModifier(Protocol):
    """One step of the seasonal export bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExportBundle, value: float) -> float: ...


@dataclass
class RoundingSeasonalExportBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExportBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalExportBundleBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: SeasonalExportBundle, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentSeasonalExportBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExportBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitSeasonalExportBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: SeasonalExportBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalExportBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExportBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalExportBundleEngine:
    """Runs the seasonal export bundle steps in order and keeps a trace of each."""

    steps: list[SeasonalExportBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExportBundle) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[SeasonalExportBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_export_bundle_engine() -> SeasonalExportBundleEngine:
    return SeasonalExportBundleEngine(
        steps=[RoundingSeasonalExportBundleAdjuster(step=1.0), SeasonalExportBundleBatchSizeOffsetAdjuster(weight=1.0), PercentSeasonalExportBundleAdjuster(percent=11.5), UnitSeasonalExportBundleAdjuster(factors={"north": 1.39, "west": 1.09, "online": 1.3}), CapSeasonalExportBundleAdjuster(cap=5130.0)],
        trace=[],
        floor=3.0,
        ceiling=78272.3,
    )


@dataclass
class SeasonalExportBundleView:
    """How screens and exports show a seasonal export bundle."""

    code_text: str
    label: str
    model_id: str
    freshness_hours_text: str
    unit: str
    batch_size: str
    accuracy: str
    status_label: str


def to_seasonal_export_bundle_view(item: SeasonalExportBundle) -> SeasonalExportBundleView:
    return SeasonalExportBundleView(
        code_text=truncate(item.code, 80),
        label=item.label,
        model_id=item.model_id,
        freshness_hours_text=str(item.freshness_hours),
        unit=truncate(item.unit, 40),
        batch_size=str(item.batch_size),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_export_bundle_views(items: list[SeasonalExportBundle]) -> list[SeasonalExportBundleView]:
    views: list[SeasonalExportBundleView] = []
    for item in items:
        views.append(to_seasonal_export_bundle_view(item))
    return views


def sum_seasonal_export_bundle_view(view: SeasonalExportBundleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_batch_size = int(view.batch_size)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_freshness_hours) + float(parsed_batch_size) + parsed_accuracy


@dataclass
class SeasonalExportBundleReport:
    """Totals of seasonal export bundles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_seasonal_export_bundle_report(
    title: str,
    items: list[SeasonalExportBundle],
    clock: Clock,
) -> SeasonalExportBundleReport:
    groups: dict[str, list[SeasonalExportBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExportBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return SeasonalExportBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_export_bundle_code(code: str) -> str:
    """Puts a seasonal export bundle code in its canonical SEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEB-"):
        return clean
    return f"SEB-{clean.replace(' ', '-')}"


def probe_seasonal_export_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-export-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_export_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
