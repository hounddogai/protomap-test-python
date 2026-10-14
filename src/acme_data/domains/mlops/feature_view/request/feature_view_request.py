"""Feature view requests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewRequestStatus(StrEnum):
    """Where a feature view request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FeatureViewRequest:
    """A feature view request as the feature view team keeps it."""

    code: str
    label: str
    amount: float
    bytes_scanned: int
    schema_version: int
    ends_at: int
    watermark: int
    status: FeatureViewRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewRequestStatus) -> bool:
        match self.status:
            case FeatureViewRequestStatus.NEW:
                return next_ == FeatureViewRequestStatus.QUEUED or next_ == FeatureViewRequestStatus.DONE
            case FeatureViewRequestStatus.QUEUED:
                match next_:
                    case FeatureViewRequestStatus.RUNNING | FeatureViewRequestStatus.FAILED:
                        return True
                return False
            case FeatureViewRequestStatus.RUNNING:
                match next_:
                    case FeatureViewRequestStatus.FAILED:
                        return True
                return False
            case FeatureViewRequestStatus.DONE:
                return next_ == FeatureViewRequestStatus.FAILED
        return False

    def move_to(self, next_: FeatureViewRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) * float(self.ends_at), 2)

    def copy(self) -> FeatureViewRequest:
        return FeatureViewRequest(
            code=self.code,
            label=self.label,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_request(code: str, label: str) -> FeatureViewRequest:
    """Starts a feature view request in status new."""
    return FeatureViewRequest(
        code=code,
        label=label,
        amount=0.0,
        bytes_scanned=0,
        schema_version=0,
        ends_at=0,
        watermark=0,
        status=FeatureViewRequestStatus.NEW,
    )


class FeatureViewRequestRule(Protocol):
    """A rule a feature view request must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewRequest) -> list[str]: ...


@dataclass
class FeatureViewRequestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewRequest) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewRequestAmountRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewRequest) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewRequestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewRequest) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewRequestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewRequest) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewRequestValidator:
    """Runs every rule of a feature view request."""

    rules: list[FeatureViewRequestRule]

    def validate(self, item: FeatureViewRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_request_validator() -> FeatureViewRequestValidator:
    return FeatureViewRequestValidator(
        rules=[FeatureViewRequestSchemaVersionRangeRule(min=120, max=255), FeatureViewRequestAmountRangeRule(min=8.1, max=2033.6), FeatureViewRequestEndsAtRangeRule(min=80, max=86400), FeatureViewRequestBytesScannedRangeRule(min=3600, max=86400)],
    )


class FeatureViewRequestStep(Protocol):
    """One step of the feature view request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewRequest, value: float) -> float: ...


@dataclass
class TieredFeatureViewRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFeatureViewRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelFeatureViewRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FeatureViewRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFeatureViewRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewRequestAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: FeatureViewRequest, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class RoundingFeatureViewRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FeatureViewRequestEngine:
    """Runs the feature view request steps in order and keeps a trace of each."""

    steps: list[FeatureViewRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewRequest) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_request_engine() -> FeatureViewRequestEngine:
    return FeatureViewRequestEngine(
        steps=[TieredFeatureViewRequestAdjuster(bounds=[3829.0, 9586.0], rates=[1.19, 1.06]), MinimumFeatureViewRequestAdjuster(minimum=2.8), LabelFeatureViewRequestAdjuster(factors={"retail": 0.84}), PercentFeatureViewRequestAdjuster(percent=1.3), FeatureViewRequestAmountOffsetAdjuster(weight=1.55), RoundingFeatureViewRequestAdjuster(step=0.05)],
        trace=[],
        floor=1.5,
        ceiling=10964.9,
    )


@dataclass
class FeatureViewRequestView:
    """How screens and exports show a feature view request."""

    code: str
    label: str
    amount: str
    bytes_scanned_text: str
    schema_version_text: str
    ends_at_text: str
    watermark: str
    status_label: str


def to_feature_view_request_view(item: FeatureViewRequest) -> FeatureViewRequestView:
    return FeatureViewRequestView(
        code=item.code,
        label=truncate(item.label, 80),
        amount=format(item.amount, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        schema_version_text=str(item.schema_version),
        ends_at_text=str(item.ends_at),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_request_views(items: list[FeatureViewRequest]) -> list[FeatureViewRequestView]:
    views: list[FeatureViewRequestView] = []
    for item in items:
        views.append(to_feature_view_request_view(item))
    return views


def sum_feature_view_request_view(view: FeatureViewRequestView) -> float:
    parsed_amount = float(view.amount)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_amount + float(parsed_bytes_scanned) + float(parsed_schema_version)


@dataclass
class FeatureViewRequestReport:
    """Totals of feature view requests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_feature_view_request_report(
    title: str,
    items: list[FeatureViewRequest],
    clock: Clock,
) -> FeatureViewRequestReport:
    groups: dict[str, list[FeatureViewRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return FeatureViewRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_feature_view_request_code(code: str) -> str:
    """Puts a feature view request code in its canonical FVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVR-"):
        return clean
    return f"FVR-{clean.replace(' ', '-')}"


def classify_feature_view_request(score: float) -> str:
    """Names the band a feature view request score falls in."""
    if score < 18.3:
        return "watch"
    if score < 46.7:
        return "medium"
    if score < 94.8:
        return "critical"
    return "elevated"
