"""Legacy cache entry cycles: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.pending_dimension_variance.legacy_dimension_override import (
    LegacyDimensionOverride,
)
from acme_data.domains.semantic.dimension.pending_dimension_variance.primary_dimension_score import (
    primary_dimension_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCacheEntryCycleStatus(StrEnum):
    """Where a legacy cache entry cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyCacheEntryCycle:
    """One legacy cache entry cycle, with what the planners need to act on it."""

    code: str
    name: str
    created_at: int
    minimum: float
    limit: int
    retries: int
    dataset_id: str
    margin: float
    feature_name: str
    ratio: float
    status: LegacyCacheEntryCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCacheEntryCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyCacheEntryCycleStatus) -> bool:
        match self.status:
            case LegacyCacheEntryCycleStatus.CREATED:
                match next_:
                    case LegacyCacheEntryCycleStatus.PUBLISHED | LegacyCacheEntryCycleStatus.RETIRED:
                        return True
                return False
            case LegacyCacheEntryCycleStatus.VALIDATED:
                match next_:
                    case LegacyCacheEntryCycleStatus.PUBLISHED:
                        return True
                return False
            case LegacyCacheEntryCycleStatus.PUBLISHED:
                match next_:
                    case LegacyCacheEntryCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCacheEntryCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cache entry cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy cache entry cycle'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.retries) - self.minimum, 2)

    def copy(self) -> LegacyCacheEntryCycle:
        return LegacyCacheEntryCycle(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            minimum=self.minimum,
            limit=self.limit,
            retries=self.retries,
            dataset_id=self.dataset_id,
            margin=self.margin,
            feature_name=self.feature_name,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_cache_entry_cycle(code: str, name: str) -> LegacyCacheEntryCycle:
    """Starts a legacy cache entry cycle in status created."""
    return LegacyCacheEntryCycle(
        code=code,
        name=name,
        created_at=0,
        minimum=0.0,
        limit=0,
        retries=0,
        dataset_id="",
        margin=0.0,
        feature_name="",
        ratio=0.0,
        status=LegacyCacheEntryCycleStatus.CREATED,
    )


class LegacyCacheEntryCycleRule(Protocol):
    """A rule a legacy cache entry cycle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCacheEntryCycle) -> list[str]: ...


@dataclass
class LegacyCacheEntryCycleRequiredDatasetIdRule:
    message: str

    def check(self, item: LegacyCacheEntryCycle) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCacheEntryCycleRequiredFeatureNameRule:
    message: str

    def check(self, item: LegacyCacheEntryCycle) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCacheEntryCycleCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCacheEntryCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCacheEntryCycleValidator:
    """Runs every rule of a legacy cache entry cycle."""

    rules: list[LegacyCacheEntryCycleRule]

    def validate(self, item: LegacyCacheEntryCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCacheEntryCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCacheEntryCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cache_entry_cycle_validator() -> LegacyCacheEntryCycleValidator:
    return LegacyCacheEntryCycleValidator(
        rules=[LegacyCacheEntryCycleRequiredDatasetIdRule(message="legacy cache entry cycle needs an entry"), LegacyCacheEntryCycleRequiredFeatureNameRule(message="legacy cache entry cycle needs this field"), LegacyCacheEntryCycleCodePrefixRule(prefix="ACM")],
    )


class LegacyCacheEntryCycleStep(Protocol):
    """One step of the legacy cache entry cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCacheEntryCycle, value: float) -> float: ...


@dataclass
class FlaggedLegacyCacheEntryCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCacheEntryCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCacheEntryCycleMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: LegacyCacheEntryCycle, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class NameLegacyCacheEntryCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyCacheEntryCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyCacheEntryCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCacheEntryCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyCacheEntryCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCacheEntryCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyCacheEntryCycleEngine:
    """Runs the legacy cache entry cycle steps in order and keeps a trace of each."""

    steps: list[LegacyCacheEntryCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyCacheEntryCycle) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCacheEntryCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_cache_entry_cycle_engine(flags: Registry) -> LegacyCacheEntryCycleEngine:
    return LegacyCacheEntryCycleEngine(
        steps=[FlaggedLegacyCacheEntryCycleAdjuster(flags=flags, flag="legacy-cache-entry-cycle-default", percent=-3.1), LegacyCacheEntryCycleMarginOffsetAdjuster(weight=0.05), NameLegacyCacheEntryCycleAdjuster(factors={"north": 0.88, "west": 0.95}), PercentLegacyCacheEntryCycleAdjuster(percent=5.2), RoundingLegacyCacheEntryCycleAdjuster(step=0.25)],
        trace=[],
        floor=3.4,
        ceiling=19611.8,
    )


@dataclass
class LegacyCacheEntryCycleView:
    """How screens and exports show a legacy cache entry cycle."""

    code: str
    name: str
    created_at: str
    minimum: str
    limit_text: str
    retries: str
    dataset_id: str
    margin_text: str
    feature_name: str
    ratio: str
    status_label: str


def to_legacy_cache_entry_cycle_view(item: LegacyCacheEntryCycle) -> LegacyCacheEntryCycleView:
    return LegacyCacheEntryCycleView(
        code=truncate(item.code, 80),
        name=item.name,
        created_at=str(item.created_at),
        minimum=format(item.minimum, ".2f"),
        limit_text=str(item.limit),
        retries=str(item.retries),
        dataset_id=item.dataset_id,
        margin_text=format(item.margin, ".2f"),
        feature_name=truncate(item.feature_name, 80),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cache_entry_cycle_views(items: list[LegacyCacheEntryCycle]) -> list[LegacyCacheEntryCycleView]:
    views: list[LegacyCacheEntryCycleView] = []
    for item in items:
        views.append(to_legacy_cache_entry_cycle_view(item))
    return views


def sum_legacy_cache_entry_cycle_view(view: LegacyCacheEntryCycleView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_minimum = float(view.minimum)
    parsed_limit = int(view.limit_text)
    return float(parsed_created_at) + parsed_minimum + float(parsed_limit)


@dataclass
class LegacyCacheEntryCycleReport:
    """Totals of legacy cache entry cycles by name."""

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


def build_legacy_cache_entry_cycle_report(
    title: str,
    items: list[LegacyCacheEntryCycle],
    clock: Clock,
) -> LegacyCacheEntryCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCacheEntryCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_cache_entry_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_legacy_cache_entry_cycle(score: float) -> str:
    """Names the band a legacy cache entry cycle score falls in."""
    if score < 25.8:
        return "critical"
    if score < 44.1:
        return "minimal"
    if score < 85.8:
        return "medium"
    return "elevated"


def legacy_cache_entry_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96511.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96511.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_cache_entry_cycle_code(code: str) -> str:
    """Puts a legacy cache entry cycle code in its canonical LCEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCEC-"):
        return clean
    return f"LCEC-{clean.replace(' ', '-')}"


def summarize_legacy_dimension_overrides_for_cycle(items: list[LegacyDimensionOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_legacy_cache_entry_cycles_from_override(
    items: list[LegacyDimensionOverride],
) -> list[LegacyCacheEntryCycle]:
    out: list[LegacyCacheEntryCycle] = []
    for item in items:
        derived = new_legacy_cache_entry_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_legacy_cache_entry_cycle(item: LegacyCacheEntryCycle) -> float:
    return primary_dimension_score_weight(2, True)
