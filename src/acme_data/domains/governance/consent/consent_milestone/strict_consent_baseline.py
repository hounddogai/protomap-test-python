"""Strict consent baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictConsentBaselineStatus(StrEnum):
    """Where a strict consent baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictConsentBaseline:
    """A strict consent baseline. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    checksum: str
    grace_days: int
    pinned: bool
    status: StrictConsentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsentBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictConsentBaselineStatus) -> bool:
        match self.status:
            case StrictConsentBaselineStatus.CREATED:
                match next_:
                    case StrictConsentBaselineStatus.PUBLISHED | StrictConsentBaselineStatus.RETIRED:
                        return True
                return False
            case StrictConsentBaselineStatus.VALIDATED:
                return next_ == StrictConsentBaselineStatus.PUBLISHED or next_ == StrictConsentBaselineStatus.RETIRED
            case StrictConsentBaselineStatus.PUBLISHED:
                return next_ == StrictConsentBaselineStatus.RETIRED
        return False

    def move_to(self, next_: StrictConsentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consent baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict consent baseline'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.bytes_scanned), 2)

    def copy(self) -> StrictConsentBaseline:
        return StrictConsentBaseline(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            grace_days=self.grace_days,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_consent_baseline(code: str, title: str) -> StrictConsentBaseline:
    """Starts a strict consent baseline in status created."""
    return StrictConsentBaseline(
        code=code,
        title=title,
        bytes_scanned=0,
        checksum="",
        grace_days=0,
        pinned=False,
        status=StrictConsentBaselineStatus.CREATED,
    )


class StrictConsentBaselineRule(Protocol):
    """A rule a strict consent baseline must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsentBaseline) -> list[str]: ...


@dataclass
class StrictConsentBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictConsentBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class StrictConsentBaselineChecksumLengthRule:
    max_length: int

    def check(self, item: StrictConsentBaseline) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsentBaselineTitleLengthRule:
    max_length: int

    def check(self, item: StrictConsentBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsentBaselineRequiredTitleRule:
    message: str

    def check(self, item: StrictConsentBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsentBaselineValidator:
    """Runs every rule of a strict consent baseline."""

    rules: list[StrictConsentBaselineRule]

    def validate(self, item: StrictConsentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConsentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consent_baseline_validator() -> StrictConsentBaselineValidator:
    return StrictConsentBaselineValidator(
        rules=[StrictConsentBaselineAllowedTitleRule(allowed=["rolling", "regional", "capped"]), StrictConsentBaselineChecksumLengthRule(max_length=1000), StrictConsentBaselineTitleLengthRule(max_length=16), StrictConsentBaselineRequiredTitleRule(message="strict consent baseline needs this field")],
    )


class StrictConsentBaselineAdjuster(Protocol):
    """One step of the strict consent baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConsentBaseline, value: float) -> float: ...


@dataclass
class TieredStrictConsentBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConsentBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictConsentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictConsentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictConsentBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictConsentBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictConsentBaselineEngine:
    """Runs the strict consent baseline steps in order and keeps a trace of each."""

    steps: list[StrictConsentBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictConsentBaseline) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[StrictConsentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_consent_baseline_engine() -> StrictConsentBaselineEngine:
    return StrictConsentBaselineEngine(
        steps=[TieredStrictConsentBaselineAdjuster(bounds=[3287.0, 9920.0], rates=[1.05, 1.13]), MinimumStrictConsentBaselineAdjuster(minimum=5.1), RoundingStrictConsentBaselineAdjuster(step=0.05)],
        trace=[],
        floor=4.9,
        ceiling=68640.6,
    )


@dataclass
class StrictConsentBaselineView:
    """How screens and exports show a strict consent baseline."""

    code: str
    title: str
    bytes_scanned_text: str
    checksum: str
    grace_days: str
    pinned: str
    status_label: str


def to_strict_consent_baseline_view(item: StrictConsentBaseline) -> StrictConsentBaselineView:
    return StrictConsentBaselineView(
        code=item.code,
        title=item.title,
        bytes_scanned_text=str(item.bytes_scanned),
        checksum=item.checksum,
        grace_days=str(item.grace_days),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_consent_baseline_views(items: list[StrictConsentBaseline]) -> list[StrictConsentBaselineView]:
    views: list[StrictConsentBaselineView] = []
    for item in items:
        views.append(to_strict_consent_baseline_view(item))
    return views


def sum_strict_consent_baseline_view(view: StrictConsentBaselineView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_bytes_scanned) + float(parsed_grace_days)


@dataclass
class StrictConsentBaselineReport:
    """Totals of strict consent baselines by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_consent_baseline_report(
    title: str,
    items: list[StrictConsentBaseline],
    clock: Clock,
) -> StrictConsentBaselineReport:
    groups: dict[str, list[StrictConsentBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConsentBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return StrictConsentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_consent_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_strict_consent_baseline_code(code: str) -> str:
    """Puts a strict consent baseline code in its canonical SCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCB-"):
        return clean
    return f"SCB-{clean.replace(' ', '-')}"
