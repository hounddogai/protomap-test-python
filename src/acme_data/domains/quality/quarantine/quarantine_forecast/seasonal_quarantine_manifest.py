"""Seasonal quarantine manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQuarantineManifestStatus(StrEnum):
    """Where a seasonal quarantine manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalQuarantineManifest:
    """The record of a seasonal quarantine manifest and its current status."""

    code: str
    name: str
    revision: int
    segment: str
    title: str
    attributes: dict[str, str]
    archived: bool
    watermark: int
    source: str
    status: SeasonalQuarantineManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQuarantineManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQuarantineManifestStatus) -> bool:
        match self.status:
            case SeasonalQuarantineManifestStatus.DRAFT:
                match next_:
                    case SeasonalQuarantineManifestStatus.ACTIVE | SeasonalQuarantineManifestStatus.CLOSED:
                        return True
                return False
            case SeasonalQuarantineManifestStatus.PENDING:
                match next_:
                    case SeasonalQuarantineManifestStatus.SUSPENDED:
                        return True
                return False
            case SeasonalQuarantineManifestStatus.ACTIVE:
                match next_:
                    case SeasonalQuarantineManifestStatus.SUSPENDED | SeasonalQuarantineManifestStatus.CLOSED:
                        return True
                return False
            case SeasonalQuarantineManifestStatus.SUSPENDED:
                return next_ == SeasonalQuarantineManifestStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalQuarantineManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal quarantine manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.revision) - float(self.watermark), 2)

    def copy(self) -> SeasonalQuarantineManifest:
        return SeasonalQuarantineManifest(
            code=self.code,
            name=self.name,
            revision=self.revision,
            segment=self.segment,
            title=self.title,
            attributes=self.attributes,
            archived=self.archived,
            watermark=self.watermark,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_quarantine_manifest(code: str, name: str) -> SeasonalQuarantineManifest:
    """Starts a seasonal quarantine manifest in status draft."""
    return SeasonalQuarantineManifest(
        code=code,
        name=name,
        revision=0,
        segment="",
        title="",
        attributes={},
        archived=False,
        watermark=0,
        source="",
        status=SeasonalQuarantineManifestStatus.DRAFT,
    )


class SeasonalQuarantineManifestRule(Protocol):
    """A rule a seasonal quarantine manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQuarantineManifest) -> list[str]: ...


@dataclass
class SeasonalQuarantineManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalQuarantineManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class SeasonalQuarantineManifestArchivedGuardRule:
    limit: int

    def check(self, item: SeasonalQuarantineManifest) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class SeasonalQuarantineManifestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalQuarantineManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQuarantineManifestSegmentLengthRule:
    max_length: int

    def check(self, item: SeasonalQuarantineManifest) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQuarantineManifestValidator:
    """Runs every rule of a seasonal quarantine manifest."""

    rules: list[SeasonalQuarantineManifestRule]

    def validate(self, item: SeasonalQuarantineManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQuarantineManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQuarantineManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_quarantine_manifest_validator() -> SeasonalQuarantineManifestValidator:
    return SeasonalQuarantineManifestValidator(
        rules=[SeasonalQuarantineManifestAllowedCodeRule(allowed=["scheduled"]), SeasonalQuarantineManifestArchivedGuardRule(limit=3600), SeasonalQuarantineManifestCodeLengthRule(max_length=16), SeasonalQuarantineManifestSegmentLengthRule(max_length=64)],
    )


class SeasonalQuarantineManifestFactor(Protocol):
    """One step of the seasonal quarantine manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQuarantineManifest, value: float) -> float: ...


@dataclass
class RoundingSeasonalQuarantineManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalQuarantineManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalQuarantineManifestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SeasonalQuarantineManifest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentSeasonalQuarantineManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQuarantineManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalQuarantineManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQuarantineManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentSeasonalQuarantineManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalQuarantineManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalQuarantineManifestEngine:
    """Runs the seasonal quarantine manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalQuarantineManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalQuarantineManifest) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalQuarantineManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_quarantine_manifest_engine() -> SeasonalQuarantineManifestEngine:
    return SeasonalQuarantineManifestEngine(
        steps=[RoundingSeasonalQuarantineManifestAdjuster(step=0.1), SeasonalQuarantineManifestRevisionOffsetAdjuster(weight=2.0), PercentSeasonalQuarantineManifestAdjuster(percent=1.1), TieredSeasonalQuarantineManifestAdjuster(bounds=[3911.0, 7945.0], rates=[0.99, 1.06]), SegmentSeasonalQuarantineManifestAdjuster(factors={"retail": 0.76, "north": 0.97})],
        trace=[],
        floor=4.1,
        ceiling=87796.1,
    )


@dataclass
class SeasonalQuarantineManifestView:
    """How screens and exports show a seasonal quarantine manifest."""

    code_text: str
    name_text: str
    revision_text: str
    segment_text: str
    title: str
    archived_text: str
    watermark: str
    source_text: str
    status_label: str


def to_seasonal_quarantine_manifest_view(item: SeasonalQuarantineManifest) -> SeasonalQuarantineManifestView:
    return SeasonalQuarantineManifestView(
        code_text=item.code,
        name_text=item.name,
        revision_text=str(item.revision),
        segment_text=item.segment,
        title=item.title,
        archived_text=f"{item.archived}",
        watermark=str(item.watermark),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_quarantine_manifest_views(
    items: list[SeasonalQuarantineManifest],
) -> list[SeasonalQuarantineManifestView]:
    views: list[SeasonalQuarantineManifestView] = []
    for item in items:
        views.append(to_seasonal_quarantine_manifest_view(item))
    return views


def sum_seasonal_quarantine_manifest_view(view: SeasonalQuarantineManifestView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_revision) + float(parsed_watermark)


@dataclass
class SeasonalQuarantineManifestReport:
    """Totals of seasonal quarantine manifests by segment."""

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


def build_seasonal_quarantine_manifest_report(
    title: str,
    items: list[SeasonalQuarantineManifest],
    clock: Clock,
) -> SeasonalQuarantineManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalQuarantineManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_quarantine_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23164.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23164.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_quarantine_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-quarantine-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_quarantine_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_seasonal_quarantine_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
