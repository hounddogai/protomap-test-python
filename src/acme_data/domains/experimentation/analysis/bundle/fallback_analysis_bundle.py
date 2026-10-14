"""Fallback analysis bundles: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_audit.guardrail_allocation import (
    guardrail_allocation_weight,
)
from acme_data.domains.experimentation.guardrail.guardrail_audit.guardrail_draft import GuardrailDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackAnalysisBundleStatus(StrEnum):
    """Where a fallback analysis bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackAnalysisBundle:
    """One fallback analysis bundle, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    unit: str
    bytes_scanned: int
    category: str
    grace_days: int
    status: FallbackAnalysisBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAnalysisBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackAnalysisBundleStatus) -> bool:
        match self.status:
            case FallbackAnalysisBundleStatus.OPEN:
                match next_:
                    case FallbackAnalysisBundleStatus.RESOLVED:
                        return True
                return False
            case FallbackAnalysisBundleStatus.IN_REVIEW:
                return next_ == FallbackAnalysisBundleStatus.REOPENED or next_ == FallbackAnalysisBundleStatus.ARCHIVED
            case FallbackAnalysisBundleStatus.RESOLVED:
                return next_ == FallbackAnalysisBundleStatus.REOPENED or next_ == FallbackAnalysisBundleStatus.ARCHIVED
            case FallbackAnalysisBundleStatus.REOPENED:
                return next_ == FallbackAnalysisBundleStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackAnalysisBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback analysis bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) - float(self.bytes_scanned), 2)

    def copy(self) -> FallbackAnalysisBundle:
        return FallbackAnalysisBundle(
            code=self.code,
            name=self.name,
            notes=self.notes,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            category=self.category,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_analysis_bundle(code: str, name: str) -> FallbackAnalysisBundle:
    """Starts a fallback analysis bundle in status open."""
    return FallbackAnalysisBundle(
        code=code,
        name=name,
        notes="",
        unit="",
        bytes_scanned=0,
        category="",
        grace_days=0,
        status=FallbackAnalysisBundleStatus.OPEN,
    )


class FallbackAnalysisBundleRule(Protocol):
    """A rule a fallback analysis bundle must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAnalysisBundle) -> list[str]: ...


@dataclass
class FallbackAnalysisBundleRequiredUnitRule:
    message: str

    def check(self, item: FallbackAnalysisBundle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisBundleRequiredNotesRule:
    message: str

    def check(self, item: FallbackAnalysisBundle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisBundleNotesLengthRule:
    max_length: int

    def check(self, item: FallbackAnalysisBundle) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAnalysisBundleValidator:
    """Runs every rule of a fallback analysis bundle."""

    rules: list[FallbackAnalysisBundleRule]

    def validate(self, item: FallbackAnalysisBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackAnalysisBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAnalysisBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_analysis_bundle_validator() -> FallbackAnalysisBundleValidator:
    return FallbackAnalysisBundleValidator(
        rules=[FallbackAnalysisBundleRequiredUnitRule(message="fallback analysis bundle needs a value"), FallbackAnalysisBundleRequiredNotesRule(message="fallback analysis bundle needs an entry"), FallbackAnalysisBundleNotesLengthRule(max_length=80)],
    )


class FallbackAnalysisBundleModifier(Protocol):
    """One step of the fallback analysis bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float: ...


@dataclass
class PercentFallbackAnalysisBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitFallbackAnalysisBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackAnalysisBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackAnalysisBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackAnalysisBundleGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class MinimumFallbackAnalysisBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackAnalysisBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackAnalysisBundleEngine:
    """Runs the fallback analysis bundle steps in order and keeps a trace of each."""

    steps: list[FallbackAnalysisBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackAnalysisBundle) -> float:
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

    def evaluate_all(self, items: list[FallbackAnalysisBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_analysis_bundle_engine() -> FallbackAnalysisBundleEngine:
    return FallbackAnalysisBundleEngine(
        steps=[PercentFallbackAnalysisBundleAdjuster(percent=11.3), UnitFallbackAnalysisBundleAdjuster(factors={"east": 0.97, "south": 0.79, "online": 1.32}), TieredFallbackAnalysisBundleAdjuster(bounds=[1326.0, 6190.0, 8913.0, 9287.0], rates=[0.85, 0.96, 0.96, 1.03]), RoundingFallbackAnalysisBundleAdjuster(step=0.5), FallbackAnalysisBundleGraceDaysOffsetAdjuster(weight=1.55), MinimumFallbackAnalysisBundleAdjuster(minimum=36.1)],
        trace=[],
        floor=2.0,
        ceiling=51861.5,
    )


@dataclass
class FallbackAnalysisBundleView:
    """How screens and exports show a fallback analysis bundle."""

    code: str
    name_text: str
    notes: str
    unit: str
    bytes_scanned_text: str
    category_text: str
    grace_days: str
    status_label: str


def to_fallback_analysis_bundle_view(item: FallbackAnalysisBundle) -> FallbackAnalysisBundleView:
    return FallbackAnalysisBundleView(
        code=item.code,
        name_text=item.name,
        notes=item.notes,
        unit=truncate(item.unit, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        category_text=item.category,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_analysis_bundle_views(items: list[FallbackAnalysisBundle]) -> list[FallbackAnalysisBundleView]:
    views: list[FallbackAnalysisBundleView] = []
    for item in items:
        views.append(to_fallback_analysis_bundle_view(item))
    return views


def sum_fallback_analysis_bundle_view(view: FallbackAnalysisBundleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_bytes_scanned) + float(parsed_grace_days)


@dataclass
class FallbackAnalysisBundleReport:
    """Totals of fallback analysis bundles by unit."""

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


def build_fallback_analysis_bundle_report(
    title: str,
    items: list[FallbackAnalysisBundle],
    clock: Clock,
) -> FallbackAnalysisBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackAnalysisBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_fallback_analysis_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_analysis_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_fallback_analysis_bundle(score: float) -> str:
    """Names the band a fallback analysis bundle score falls in."""
    if score < 7.5:
        return "critical"
    if score < 11.8:
        return "medium"
    if score < 46.6:
        return "low"
    return "watch"


def normalize_fallback_analysis_bundle_code(code: str) -> str:
    """Puts a fallback analysis bundle code in its canonical FAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FAB-"):
        return clean
    return f"FAB-{clean.replace(' ', '-')}"


def summarize_guardrail_drafts_for_bundle(items: list[GuardrailDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_fallback_analysis_bundles_from_draft(items: list[GuardrailDraft]) -> list[FallbackAnalysisBundle]:
    out: list[FallbackAnalysisBundle] = []
    for item in items:
        derived = new_fallback_analysis_bundle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_fallback_analysis_bundle_extra(item: FallbackAnalysisBundle) -> float:
    return guardrail_allocation_weight(1, True)
