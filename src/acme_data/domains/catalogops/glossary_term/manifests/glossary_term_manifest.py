"""Glossary term manifests: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.milestone.regional_classification_policy import (
    regional_classification_policy_weight,
)
from acme_data.domains.catalogops.classification.milestone.strict_classification_milestone import (
    StrictClassificationMilestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermManifestStatus(StrEnum):
    """Where a glossary term manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlossaryTermManifest:
    """A glossary term manifest. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    active: bool
    threshold: float
    created_at: int
    margin: float
    batch_size: int
    attempts: int
    duration_minutes: int
    ratio: float
    status: GlossaryTermManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermManifestStatus) -> bool:
        match self.status:
            case GlossaryTermManifestStatus.PROPOSED:
                return next_ == GlossaryTermManifestStatus.APPROVED
            case GlossaryTermManifestStatus.APPROVED:
                match next_:
                    case GlossaryTermManifestStatus.REJECTED:
                        return True
                return False
            case GlossaryTermManifestStatus.REJECTED:
                match next_:
                    case GlossaryTermManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.duration_minutes) + self.margin, 2)

    def copy(self) -> GlossaryTermManifest:
        return GlossaryTermManifest(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            active=self.active,
            threshold=self.threshold,
            created_at=self.created_at,
            margin=self.margin,
            batch_size=self.batch_size,
            attempts=self.attempts,
            duration_minutes=self.duration_minutes,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_manifest(code: str, name: str) -> GlossaryTermManifest:
    """Starts a glossary term manifest in status proposed."""
    return GlossaryTermManifest(
        code=code,
        name=name,
        quantity=0,
        active=False,
        threshold=0.0,
        created_at=0,
        margin=0.0,
        batch_size=0,
        attempts=0,
        duration_minutes=0,
        ratio=0.0,
        status=GlossaryTermManifestStatus.PROPOSED,
    )


class GlossaryTermManifestAdjuster(Protocol):
    """One step of the glossary term manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermManifest, value: float) -> float: ...


@dataclass
class GlossaryTermManifestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: GlossaryTermManifest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class RoundingGlossaryTermManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlossaryTermManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermManifestEngine:
    """Runs the glossary term manifest steps in order and keeps a trace of each."""

    steps: list[GlossaryTermManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermManifest) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[GlossaryTermManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_manifest_engine() -> GlossaryTermManifestEngine:
    return GlossaryTermManifestEngine(
        steps=[GlossaryTermManifestMarginOffsetAdjuster(weight=1.63), RoundingGlossaryTermManifestAdjuster(step=0.05), TieredGlossaryTermManifestAdjuster(bounds=[7864.0, 8958.0, 9227.0, 9307.0], rates=[0.95, 1.17, 1.08, 0.99])],
        trace=[],
        floor=1.6,
        ceiling=93769.7,
    )


@dataclass
class GlossaryTermManifestView:
    """How screens and exports show a glossary term manifest."""

    code: str
    name: str
    quantity_text: str
    active: str
    threshold: str
    created_at: str
    margin: str
    batch_size: str
    attempts: str
    duration_minutes: str
    ratio: str
    status_label: str


def to_glossary_term_manifest_view(item: GlossaryTermManifest) -> GlossaryTermManifestView:
    return GlossaryTermManifestView(
        code=item.code,
        name=item.name,
        quantity_text=str(item.quantity),
        active=f"{item.active}",
        threshold=format(item.threshold, ".2f"),
        created_at=str(item.created_at),
        margin=format(item.margin, ".2f"),
        batch_size=str(item.batch_size),
        attempts=str(item.attempts),
        duration_minutes=str(item.duration_minutes),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_manifest_views(items: list[GlossaryTermManifest]) -> list[GlossaryTermManifestView]:
    views: list[GlossaryTermManifestView] = []
    for item in items:
        views.append(to_glossary_term_manifest_view(item))
    return views


def sum_glossary_term_manifest_view(view: GlossaryTermManifestView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_threshold = float(view.threshold)
    parsed_created_at = int(view.created_at)
    return float(parsed_quantity) + parsed_threshold + float(parsed_created_at)


@dataclass
class GlossaryTermManifestReport:
    """Totals of glossary term manifests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_glossary_term_manifest_report(
    title: str,
    items: list[GlossaryTermManifest],
    clock: Clock,
) -> GlossaryTermManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_glossary_term_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def glossary_term_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17766.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17766.0:
            break
        spent += amount
        accepted += 1
    return accepted


def glossary_term_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_classification_milestones_for_manifest(
    items: list[StrictClassificationMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_glossary_term_manifests_from_milestone(
    items: list[StrictClassificationMilestone],
) -> list[GlossaryTermManifest]:
    out: list[GlossaryTermManifest] = []
    for item in items:
        derived = new_glossary_term_manifest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_glossary_term_manifest(item: GlossaryTermManifest) -> float:
    return regional_classification_policy_weight(1, True)
