"""Budget bundles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetBundleStatus(StrEnum):
    """Where a budget bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BudgetBundle:
    """The record of a budget bundle and its current status."""

    code: str
    name: str
    threshold: float
    margin: float
    drift: float
    visible: bool
    starts_at: int
    updated_at: int
    dataset_id: str
    limit: int
    status: BudgetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetBundleStatus) -> bool:
        match self.status:
            case BudgetBundleStatus.CREATED:
                match next_:
                    case BudgetBundleStatus.VALIDATED | BudgetBundleStatus.PUBLISHED:
                        return True
                return False
            case BudgetBundleStatus.VALIDATED:
                match next_:
                    case BudgetBundleStatus.PUBLISHED | BudgetBundleStatus.RETIRED:
                        return True
                return False
            case BudgetBundleStatus.PUBLISHED:
                match next_:
                    case BudgetBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.margin - float(self.limit), 2)

    def copy(self) -> BudgetBundle:
        return BudgetBundle(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            margin=self.margin,
            drift=self.drift,
            visible=self.visible,
            starts_at=self.starts_at,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_bundle(code: str, name: str) -> BudgetBundle:
    """Starts a budget bundle in status created."""
    return BudgetBundle(
        code=code,
        name=name,
        threshold=0.0,
        margin=0.0,
        drift=0.0,
        visible=False,
        starts_at=0,
        updated_at=0,
        dataset_id="",
        limit=0,
        status=BudgetBundleStatus.CREATED,
    )


class BudgetBundleRule(Protocol):
    """A rule a budget bundle must pass. Check returns its problems, or none."""

    def check(self, item: BudgetBundle) -> list[str]: ...


@dataclass
class BudgetBundleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetBundle) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class BudgetBundleMarginRangeRule:
    min: float
    max: float

    def check(self, item: BudgetBundle) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetBundleAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: BudgetBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is unknown"]
        return []


@dataclass
class BudgetBundleValidator:
    """Runs every rule of a budget bundle."""

    rules: list[BudgetBundleRule]

    def validate(self, item: BudgetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_bundle_validator() -> BudgetBundleValidator:
    return BudgetBundleValidator(
        rules=[BudgetBundleStartsAtRangeRule(min=64, max=120), BudgetBundleMarginRangeRule(min=6.3, max=1036.8), BudgetBundleAllowedDatasetIdRule(allowed=["global"])],
    )


@dataclass
class BudgetBundleView:
    """How screens and exports show a budget bundle."""

    code: str
    name: str
    threshold_text: str
    margin: str
    drift_text: str
    visible: str
    starts_at: str
    updated_at_text: str
    dataset_id: str
    limit: str
    status_label: str


def to_budget_bundle_view(item: BudgetBundle) -> BudgetBundleView:
    return BudgetBundleView(
        code=item.code,
        name=item.name,
        threshold_text=format(item.threshold, ".2f"),
        margin=format(item.margin, ".2f"),
        drift_text=format(item.drift, ".2f"),
        visible=f"{item.visible}",
        starts_at=str(item.starts_at),
        updated_at_text=str(item.updated_at),
        dataset_id=item.dataset_id,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_budget_bundle_views(items: list[BudgetBundle]) -> list[BudgetBundleView]:
    views: list[BudgetBundleView] = []
    for item in items:
        views.append(to_budget_bundle_view(item))
    return views


def sum_budget_bundle_view(view: BudgetBundleView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_margin = float(view.margin)
    parsed_drift = float(view.drift_text)
    return parsed_threshold + parsed_margin + parsed_drift


@dataclass
class BudgetBundleReport:
    """Totals of budget bundles by name."""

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


def build_budget_bundle_report(title: str, items: list[BudgetBundle], clock: Clock) -> BudgetBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return BudgetBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_budget_bundle(score: float) -> str:
    """Names the band a budget bundle score falls in."""
    if score < 47.8:
        return "elevated"
    if score < 64.0:
        return "medium"
    return "high"


def normalize_budget_bundle_code(code: str) -> str:
    """Puts a budget bundle code in its canonical BB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BB-"):
        return clean
    return f"BB-{clean.replace(' ', '-')}"
