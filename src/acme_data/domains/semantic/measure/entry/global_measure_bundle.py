"""Global measure bundles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalMeasureBundleStatus(StrEnum):
    """Where a global measure bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalMeasureBundle:
    """One global measure bundle, with what the planners need to act on it."""

    code: str
    name: str
    score: float
    threshold: float
    maximum: float
    summary: str
    revision: int
    ratio: float
    source: str
    version: int
    status: GlobalMeasureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMeasureBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalMeasureBundleStatus) -> bool:
        match self.status:
            case GlobalMeasureBundleStatus.NEW:
                match next_:
                    case GlobalMeasureBundleStatus.QUEUED | GlobalMeasureBundleStatus.FAILED:
                        return True
                return False
            case GlobalMeasureBundleStatus.QUEUED:
                return next_ == GlobalMeasureBundleStatus.RUNNING
            case GlobalMeasureBundleStatus.RUNNING:
                return next_ == GlobalMeasureBundleStatus.DONE
            case GlobalMeasureBundleStatus.DONE:
                match next_:
                    case GlobalMeasureBundleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMeasureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global measure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.ratio * self.maximum, 2)

    def copy(self) -> GlobalMeasureBundle:
        return GlobalMeasureBundle(
            code=self.code,
            name=self.name,
            score=self.score,
            threshold=self.threshold,
            maximum=self.maximum,
            summary=self.summary,
            revision=self.revision,
            ratio=self.ratio,
            source=self.source,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_measure_bundle(code: str, name: str) -> GlobalMeasureBundle:
    """Starts a global measure bundle in status new."""
    return GlobalMeasureBundle(
        code=code,
        name=name,
        score=0.0,
        threshold=0.0,
        maximum=0.0,
        summary="",
        revision=0,
        ratio=0.0,
        source="",
        version=0,
        status=GlobalMeasureBundleStatus.NEW,
    )


class GlobalMeasureBundleRule(Protocol):
    """A rule a global measure bundle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMeasureBundle) -> list[str]: ...


@dataclass
class GlobalMeasureBundleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMeasureBundle) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMeasureBundleScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMeasureBundle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMeasureBundleRequiredCodeRule:
    message: str

    def check(self, item: GlobalMeasureBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMeasureBundleRequiredSourceRule:
    message: str

    def check(self, item: GlobalMeasureBundle) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMeasureBundleValidator:
    """Runs every rule of a global measure bundle."""

    rules: list[GlobalMeasureBundleRule]

    def validate(self, item: GlobalMeasureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMeasureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMeasureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_measure_bundle_validator() -> GlobalMeasureBundleValidator:
    return GlobalMeasureBundleValidator(
        rules=[GlobalMeasureBundleRevisionRangeRule(min=32, max=80), GlobalMeasureBundleScoreRangeRule(min=6.8, max=491.0), GlobalMeasureBundleRequiredCodeRule(message="global measure bundle needs an entry"), GlobalMeasureBundleRequiredSourceRule(message="global measure bundle needs a value")],
    )


@dataclass
class GlobalMeasureBundleReport:
    """Totals of global measure bundles by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_global_measure_bundle_report(
    title: str,
    items: list[GlobalMeasureBundle],
    clock: Clock,
) -> GlobalMeasureBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalMeasureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_measure_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_global_measure_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
