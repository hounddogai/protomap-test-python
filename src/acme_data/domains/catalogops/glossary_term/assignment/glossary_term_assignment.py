"""Glossary term assignments: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.rollup.glossary_term_checkpoint import (
    glossary_term_checkpoint_weight,
)
from acme_data.domains.catalogops.glossary_term.rollup.glossary_term_rollup import GlossaryTermRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermAssignmentStatus(StrEnum):
    """Where a glossary term assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlossaryTermAssignment:
    """A glossary term assignment as the glossary term team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    watermark: int
    model_id: str
    version: int
    expires_at: int
    archived: bool
    tags: list[str]
    status: GlossaryTermAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermAssignmentStatus) -> bool:
        match self.status:
            case GlossaryTermAssignmentStatus.DRAFT:
                match next_:
                    case GlossaryTermAssignmentStatus.ACTIVE | GlossaryTermAssignmentStatus.CLOSED:
                        return True
                return False
            case GlossaryTermAssignmentStatus.PENDING:
                match next_:
                    case GlossaryTermAssignmentStatus.ACTIVE | GlossaryTermAssignmentStatus.CLOSED:
                        return True
                return False
            case GlossaryTermAssignmentStatus.ACTIVE:
                match next_:
                    case GlossaryTermAssignmentStatus.SUSPENDED | GlossaryTermAssignmentStatus.CLOSED:
                        return True
                return False
            case GlossaryTermAssignmentStatus.SUSPENDED:
                match next_:
                    case GlossaryTermAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.expires_at) * float(self.bytes_scanned), 2)

    def copy(self) -> GlossaryTermAssignment:
        return GlossaryTermAssignment(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            watermark=self.watermark,
            model_id=self.model_id,
            version=self.version,
            expires_at=self.expires_at,
            archived=self.archived,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_assignment(code: str, title: str) -> GlossaryTermAssignment:
    """Starts a glossary term assignment in status draft."""
    return GlossaryTermAssignment(
        code=code,
        title=title,
        bytes_scanned=0,
        watermark=0,
        model_id="",
        version=0,
        expires_at=0,
        archived=False,
        tags=[],
        status=GlossaryTermAssignmentStatus.DRAFT,
    )


class GlossaryTermAssignmentModifier(Protocol):
    """One step of the glossary term assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermAssignment, value: float) -> float: ...


@dataclass
class TieredGlossaryTermAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleGlossaryTermAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlossaryTermAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermAssignmentBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: GlossaryTermAssignment, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedGlossaryTermAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlossaryTermAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermAssignmentEngine:
    """Runs the glossary term assignment steps in order and keeps a trace of each."""

    steps: list[GlossaryTermAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermAssignment) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[GlossaryTermAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_assignment_engine(flags: Registry) -> GlossaryTermAssignmentEngine:
    return GlossaryTermAssignmentEngine(
        steps=[TieredGlossaryTermAssignmentAdjuster(bounds=[3519.0, 9200.0], rates=[0.93, 1.08]), TitleGlossaryTermAssignmentAdjuster(factors={"north": 1.16, "retail": 1.12}), GlossaryTermAssignmentBytesScannedOffsetAdjuster(weight=1.92), FlaggedGlossaryTermAssignmentAdjuster(flags=flags, flag="glossary-term-assignment-primary", percent=-6.3), PercentGlossaryTermAssignmentAdjuster(percent=6.5)],
        trace=[],
        floor=3.7,
        ceiling=71898.9,
    )


@dataclass
class GlossaryTermAssignmentView:
    """How screens and exports show a glossary term assignment."""

    code: str
    title_text: str
    bytes_scanned: str
    watermark: str
    model_id: str
    version: str
    expires_at: str
    archived: str
    status_label: str


def to_glossary_term_assignment_view(item: GlossaryTermAssignment) -> GlossaryTermAssignmentView:
    return GlossaryTermAssignmentView(
        code=item.code,
        title_text=item.title,
        bytes_scanned=str(item.bytes_scanned),
        watermark=str(item.watermark),
        model_id=truncate(item.model_id, 64),
        version=str(item.version),
        expires_at=str(item.expires_at),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_assignment_views(items: list[GlossaryTermAssignment]) -> list[GlossaryTermAssignmentView]:
    views: list[GlossaryTermAssignmentView] = []
    for item in items:
        views.append(to_glossary_term_assignment_view(item))
    return views


def sum_glossary_term_assignment_view(view: GlossaryTermAssignmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_watermark = int(view.watermark)
    parsed_version = int(view.version)
    return float(parsed_bytes_scanned) + float(parsed_watermark) + float(parsed_version)


@dataclass
class GlossaryTermAssignmentReport:
    """Totals of glossary term assignments by title."""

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


def build_glossary_term_assignment_report(
    title: str,
    items: list[GlossaryTermAssignment],
    clock: Clock,
) -> GlossaryTermAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_glossary_term_assignment(score: float) -> str:
    """Names the band a glossary term assignment score falls in."""
    if score < 36.3:
        return "critical"
    if score < 67.7:
        return "elevated"
    return "minimal"


def glossary_term_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_glossary_term_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_glossary_term_rollups_for_assignment(items: list[GlossaryTermRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_glossary_term_assignments_from_rollup(items: list[GlossaryTermRollup]) -> list[GlossaryTermAssignment]:
    out: list[GlossaryTermAssignment] = []
    for item in items:
        derived = new_glossary_term_assignment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_glossary_term_assignment(item: GlossaryTermAssignment) -> float:
    return glossary_term_checkpoint_weight(3, True)
