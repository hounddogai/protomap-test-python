"""Capped glossary term snapshots: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_preference.batched_glossary_term_score import (
    batched_glossary_term_score_weight,
)
from acme_data.domains.catalogops.glossary_term.term_preference.rolling_glossary_term_override import (
    RollingGlossaryTermOverride,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedGlossaryTermSnapshotStatus(StrEnum):
    """Where a capped glossary term snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedGlossaryTermSnapshot:
    """A capped glossary term snapshot as the glossary term team keeps it."""

    code: str
    name: str
    archived: bool
    window_days: int
    batch_size: int
    unit: str
    column: str
    owner_team: str
    schema_version: int
    status: CappedGlossaryTermSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedGlossaryTermSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedGlossaryTermSnapshotStatus) -> bool:
        match self.status:
            case CappedGlossaryTermSnapshotStatus.CREATED:
                match next_:
                    case CappedGlossaryTermSnapshotStatus.PUBLISHED | CappedGlossaryTermSnapshotStatus.RETIRED:
                        return True
                return False
            case CappedGlossaryTermSnapshotStatus.VALIDATED:
                match next_:
                    case CappedGlossaryTermSnapshotStatus.RETIRED:
                        return True
                return False
            case CappedGlossaryTermSnapshotStatus.PUBLISHED:
                return next_ == CappedGlossaryTermSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: CappedGlossaryTermSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped glossary term snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.window_days) - float(self.schema_version), 2)

    def copy(self) -> CappedGlossaryTermSnapshot:
        return CappedGlossaryTermSnapshot(
            code=self.code,
            name=self.name,
            archived=self.archived,
            window_days=self.window_days,
            batch_size=self.batch_size,
            unit=self.unit,
            column=self.column,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_glossary_term_snapshot(code: str, name: str) -> CappedGlossaryTermSnapshot:
    """Starts a capped glossary term snapshot in status created."""
    return CappedGlossaryTermSnapshot(
        code=code,
        name=name,
        archived=False,
        window_days=0,
        batch_size=0,
        unit="",
        column="",
        owner_team="",
        schema_version=0,
        status=CappedGlossaryTermSnapshotStatus.CREATED,
    )


class CappedGlossaryTermSnapshotRule(Protocol):
    """A rule a capped glossary term snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]: ...


@dataclass
class CappedGlossaryTermSnapshotUnitLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermSnapshotRequiredColumnRule:
    message: str

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermSnapshotSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedGlossaryTermSnapshotColumnLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermSnapshotRequiredUnitRule:
    message: str

    def check(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermSnapshotValidator:
    """Runs every rule of a capped glossary term snapshot."""

    rules: list[CappedGlossaryTermSnapshotRule]

    def validate(self, item: CappedGlossaryTermSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedGlossaryTermSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedGlossaryTermSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_glossary_term_snapshot_validator() -> CappedGlossaryTermSnapshotValidator:
    return CappedGlossaryTermSnapshotValidator(
        rules=[CappedGlossaryTermSnapshotUnitLengthRule(max_length=80), CappedGlossaryTermSnapshotRequiredColumnRule(message="capped glossary term snapshot needs an entry"), CappedGlossaryTermSnapshotCodeLengthRule(max_length=64), CappedGlossaryTermSnapshotSchemaVersionRangeRule(min=64, max=86400), CappedGlossaryTermSnapshotColumnLengthRule(max_length=64), CappedGlossaryTermSnapshotRequiredUnitRule(message="capped glossary term snapshot needs this field")],
    )


class CappedGlossaryTermSnapshotAdjuster(Protocol):
    """One step of the capped glossary term snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedGlossaryTermSnapshot, value: float) -> float: ...


@dataclass
class CapCappedGlossaryTermSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedGlossaryTermSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedGlossaryTermSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedGlossaryTermSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitCappedGlossaryTermSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedGlossaryTermSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedGlossaryTermSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedGlossaryTermSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedGlossaryTermSnapshotEngine:
    """Runs the capped glossary term snapshot steps in order and keeps a trace of each."""

    steps: list[CappedGlossaryTermSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedGlossaryTermSnapshot) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[CappedGlossaryTermSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_glossary_term_snapshot_engine(flags: Registry) -> CappedGlossaryTermSnapshotEngine:
    return CappedGlossaryTermSnapshotEngine(
        steps=[CapCappedGlossaryTermSnapshotAdjuster(cap=1422.0), FlaggedCappedGlossaryTermSnapshotAdjuster(flags=flags, flag="capped-glossary-term-snapshot-primary", percent=4.4), UnitCappedGlossaryTermSnapshotAdjuster(factors={"retail": 1.16, "north": 0.87, "online": 0.74}), RoundingCappedGlossaryTermSnapshotAdjuster(step=0.5)],
        trace=[],
        floor=2.1,
        ceiling=30909.7,
    )


@dataclass
class CappedGlossaryTermSnapshotView:
    """How screens and exports show a capped glossary term snapshot."""

    code: str
    name: str
    archived: str
    window_days: str
    batch_size: str
    unit: str
    column: str
    owner_team: str
    schema_version: str
    status_label: str


def to_capped_glossary_term_snapshot_view(item: CappedGlossaryTermSnapshot) -> CappedGlossaryTermSnapshotView:
    return CappedGlossaryTermSnapshotView(
        code=item.code,
        name=item.name,
        archived=f"{item.archived}",
        window_days=str(item.window_days),
        batch_size=str(item.batch_size),
        unit=truncate(item.unit, 120),
        column=item.column,
        owner_team=item.owner_team,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_capped_glossary_term_snapshot_views(
    items: list[CappedGlossaryTermSnapshot],
) -> list[CappedGlossaryTermSnapshotView]:
    views: list[CappedGlossaryTermSnapshotView] = []
    for item in items:
        views.append(to_capped_glossary_term_snapshot_view(item))
    return views


def sum_capped_glossary_term_snapshot_view(view: CappedGlossaryTermSnapshotView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_batch_size = int(view.batch_size)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_window_days) + float(parsed_batch_size) + float(parsed_schema_version)


@dataclass
class CappedGlossaryTermSnapshotReport:
    """Totals of capped glossary term snapshots by unit."""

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


def build_capped_glossary_term_snapshot_report(
    title: str,
    items: list[CappedGlossaryTermSnapshot],
    clock: Clock,
) -> CappedGlossaryTermSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedGlossaryTermSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_glossary_term_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_glossary_term_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_capped_glossary_term_snapshot(score: float) -> str:
    """Names the band a capped glossary term snapshot score falls in."""
    if score < 37.6:
        return "critical"
    if score < 56.7:
        return "high"
    return "minimal"


def capped_glossary_term_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_glossary_term_overrides_for_snapshot(
    items: list[RollingGlossaryTermOverride],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_capped_glossary_term_snapshots_from_override(
    items: list[RollingGlossaryTermOverride],
) -> list[CappedGlossaryTermSnapshot]:
    out: list[CappedGlossaryTermSnapshot] = []
    for item in items:
        derived = new_capped_glossary_term_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_capped_glossary_term_snapshot(item: CappedGlossaryTermSnapshot) -> float:
    return batched_glossary_term_score_weight(1, True)
