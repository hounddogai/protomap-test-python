"""Storage tier templates: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.digest.budget_plan import classify_budget_plan
from acme_data.domains.costops.budget.digest.regional_budget_digest import RegionalBudgetDigest
from acme_data.domains.costops.idle_cluster.forecast.idle_cluster_forecast import IdleClusterForecast
from acme_data.domains.costops.idle_cluster.forecast.regional_idle_cluster_reservation import (
    regional_idle_cluster_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierTemplateStatus(StrEnum):
    """Where a storage tier template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StorageTierTemplate:
    """The record of a storage tier template and its current status."""

    code: str
    title: str
    dataset_id: str
    score: float
    duration_minutes: int
    null_ratio: float
    status: StorageTierTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StorageTierTemplateStatus) -> bool:
        match self.status:
            case StorageTierTemplateStatus.PROPOSED:
                return next_ == StorageTierTemplateStatus.APPROVED or next_ == StorageTierTemplateStatus.REJECTED
            case StorageTierTemplateStatus.APPROVED:
                return next_ == StorageTierTemplateStatus.REJECTED or next_ == StorageTierTemplateStatus.WITHDRAWN
            case StorageTierTemplateStatus.REJECTED:
                match next_:
                    case StorageTierTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(self.null_ratio * self.score, 2)

    def copy(self) -> StorageTierTemplate:
        return StorageTierTemplate(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            score=self.score,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_storage_tier_template(code: str, title: str) -> StorageTierTemplate:
    """Starts a storage tier template in status proposed."""
    return StorageTierTemplate(
        code=code,
        title=title,
        dataset_id="",
        score=0.0,
        duration_minutes=0,
        null_ratio=0.0,
        status=StorageTierTemplateStatus.PROPOSED,
    )


class StorageTierTemplateRule(Protocol):
    """A rule a storage tier template must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierTemplate) -> list[str]: ...


@dataclass
class StorageTierTemplateRequiredCodeRule:
    message: str

    def check(self, item: StorageTierTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierTemplateCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierTemplateRequiredTitleRule:
    message: str

    def check(self, item: StorageTierTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierTemplateTitleLengthRule:
    max_length: int

    def check(self, item: StorageTierTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierTemplateValidator:
    """Runs every rule of a storage tier template."""

    rules: list[StorageTierTemplateRule]

    def validate(self, item: StorageTierTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_template_validator() -> StorageTierTemplateValidator:
    return StorageTierTemplateValidator(
        rules=[StorageTierTemplateRequiredCodeRule(message="storage tier template needs this field"), StorageTierTemplateCodeLengthRule(max_length=86400), StorageTierTemplateRequiredTitleRule(message="storage tier template needs this field"), StorageTierTemplateTitleLengthRule(max_length=1000)],
    )


@dataclass
class StorageTierTemplateView:
    """How screens and exports show a storage tier template."""

    code: str
    title_text: str
    dataset_id: str
    score_text: str
    duration_minutes_text: str
    null_ratio: str
    status_label: str


def to_storage_tier_template_view(item: StorageTierTemplate) -> StorageTierTemplateView:
    return StorageTierTemplateView(
        code=item.code,
        title_text=truncate(item.title, 80),
        dataset_id=item.dataset_id,
        score_text=format(item.score, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_template_views(items: list[StorageTierTemplate]) -> list[StorageTierTemplateView]:
    views: list[StorageTierTemplateView] = []
    for item in items:
        views.append(to_storage_tier_template_view(item))
    return views


def sum_storage_tier_template_view(view: StorageTierTemplateView) -> float:
    parsed_score = float(view.score_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_score + float(parsed_duration_minutes) + parsed_null_ratio


@dataclass
class StorageTierTemplateReport:
    """Totals of storage tier templates by title."""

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


def build_storage_tier_template_report(
    title: str,
    items: list[StorageTierTemplate],
    clock: Clock,
) -> StorageTierTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_template_code(code: str) -> str:
    """Puts a storage tier template code in its canonical STT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STT-"):
        return clean
    return f"STT-{clean.replace(' ', '-')}"


def storage_tier_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_regional_budget_digests_for_template(items: list[RegionalBudgetDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_storage_tier_templates_from_digest(items: list[RegionalBudgetDigest]) -> list[StorageTierTemplate]:
    out: list[StorageTierTemplate] = []
    for item in items:
        derived = new_storage_tier_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_storage_tier_template(item: StorageTierTemplate) -> str:
    return classify_budget_plan(item.weighted_load())


def summarize_idle_cluster_forecasts_for_template(items: list[IdleClusterForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_storage_tier_templates_from_forecast(items: list[IdleClusterForecast]) -> list[StorageTierTemplate]:
    out: list[StorageTierTemplate] = []
    for item in items:
        derived = new_storage_tier_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_storage_tier_template(item: StorageTierTemplate) -> float:
    return regional_idle_cluster_reservation_weight(4, True)
