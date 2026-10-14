"""Default sync run claims: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSyncRunClaimStatus(StrEnum):
    """Where a default sync run claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultSyncRunClaim:
    """One default sync run claim, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    feature_name: str
    capacity: int
    attributes: dict[str, str]
    status: DefaultSyncRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSyncRunClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultSyncRunClaimStatus) -> bool:
        match self.status:
            case DefaultSyncRunClaimStatus.CREATED:
                match next_:
                    case DefaultSyncRunClaimStatus.RETIRED:
                        return True
                return False
            case DefaultSyncRunClaimStatus.VALIDATED:
                match next_:
                    case DefaultSyncRunClaimStatus.RETIRED:
                        return True
                return False
            case DefaultSyncRunClaimStatus.PUBLISHED:
                return next_ == DefaultSyncRunClaimStatus.RETIRED
        return False

    def move_to(self, next_: DefaultSyncRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default sync run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default sync run claim'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> DefaultSyncRunClaim:
        return DefaultSyncRunClaim(
            code=self.code,
            title=self.title,
            segment=self.segment,
            feature_name=self.feature_name,
            capacity=self.capacity,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_sync_run_claim(code: str, title: str) -> DefaultSyncRunClaim:
    """Starts a default sync run claim in status created."""
    return DefaultSyncRunClaim(
        code=code,
        title=title,
        segment="",
        feature_name="",
        capacity=0,
        attributes={},
        status=DefaultSyncRunClaimStatus.CREATED,
    )


class DefaultSyncRunClaimRule(Protocol):
    """A rule a default sync run claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSyncRunClaim) -> list[str]: ...


@dataclass
class DefaultSyncRunClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSyncRunClaim) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class DefaultSyncRunClaimSegmentLengthRule:
    max_length: int

    def check(self, item: DefaultSyncRunClaim) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSyncRunClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultSyncRunClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DefaultSyncRunClaimCodePrefixRule:
    prefix: str

    def check(self, item: DefaultSyncRunClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultSyncRunClaimValidator:
    """Runs every rule of a default sync run claim."""

    rules: list[DefaultSyncRunClaimRule]

    def validate(self, item: DefaultSyncRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultSyncRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSyncRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_sync_run_claim_validator() -> DefaultSyncRunClaimValidator:
    return DefaultSyncRunClaimValidator(
        rules=[DefaultSyncRunClaimCapacityRangeRule(min=64, max=3600), DefaultSyncRunClaimSegmentLengthRule(max_length=16), DefaultSyncRunClaimAllowedCodeRule(allowed=["adaptive"]), DefaultSyncRunClaimCodePrefixRule(prefix="ACM")],
    )


class DefaultSyncRunClaimStep(Protocol):
    """One step of the default sync run claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSyncRunClaim, value: float) -> float: ...


@dataclass
class CapDefaultSyncRunClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSyncRunClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultSyncRunClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultSyncRunClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultSyncRunClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultSyncRunClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultSyncRunClaimEngine:
    """Runs the default sync run claim steps in order and keeps a trace of each."""

    steps: list[DefaultSyncRunClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultSyncRunClaim) -> float:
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

    def evaluate_all(self, items: list[DefaultSyncRunClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_sync_run_claim_engine() -> DefaultSyncRunClaimEngine:
    return DefaultSyncRunClaimEngine(
        steps=[CapDefaultSyncRunClaimAdjuster(cap=5786.0), MinimumDefaultSyncRunClaimAdjuster(minimum=41.9), PercentDefaultSyncRunClaimAdjuster(percent=8.3)],
        trace=[],
        floor=0.9,
        ceiling=97417.2,
    )


@dataclass
class DefaultSyncRunClaimView:
    """How screens and exports show a default sync run claim."""

    code: str
    title_text: str
    segment_text: str
    feature_name_text: str
    capacity: str
    status_label: str


def to_default_sync_run_claim_view(item: DefaultSyncRunClaim) -> DefaultSyncRunClaimView:
    return DefaultSyncRunClaimView(
        code=item.code,
        title_text=item.title,
        segment_text=item.segment,
        feature_name_text=truncate(item.feature_name, 64),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_default_sync_run_claim_views(items: list[DefaultSyncRunClaim]) -> list[DefaultSyncRunClaimView]:
    views: list[DefaultSyncRunClaimView] = []
    for item in items:
        views.append(to_default_sync_run_claim_view(item))
    return views


def sum_default_sync_run_claim_view(view: DefaultSyncRunClaimView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class DefaultSyncRunClaimReport:
    """Totals of default sync run claims by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_default_sync_run_claim_report(
    title: str,
    items: list[DefaultSyncRunClaim],
    clock: Clock,
) -> DefaultSyncRunClaimReport:
    groups: dict[str, list[DefaultSyncRunClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultSyncRunClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultSyncRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_sync_run_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_default_sync_run_claim(score: float) -> str:
    """Names the band a default sync run claim score falls in."""
    if score < 3.3:
        return "ok"
    if score < 49.0:
        return "watch"
    if score < 57.4:
        return "critical"
    return "elevated"
