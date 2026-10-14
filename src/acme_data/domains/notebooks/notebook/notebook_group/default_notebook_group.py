"""Default notebook groups: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.milestone.export_ledger import export_ledger_bucket
from acme_data.domains.notebooks.export_item.milestone.weighted_export_variance import WeightedExportVariance
from acme_data.domains.notebooks.schedule.threshold.batched_schedule_target import BatchedScheduleTarget
from acme_data.domains.notebooks.schedule.threshold.tiered_schedule_threshold import (
    classify_tiered_schedule_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultNotebookGroupStatus(StrEnum):
    """Where a default notebook group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultNotebookGroup:
    """A default notebook group. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    partition: str
    external_ref: str
    notes: str
    ratio: float
    column: str
    schema_version: int
    ends_at: int
    country: str
    status: DefaultNotebookGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookGroupStatus) -> bool:
        match self.status:
            case DefaultNotebookGroupStatus.DRAFT:
                match next_:
                    case DefaultNotebookGroupStatus.PENDING:
                        return True
                return False
            case DefaultNotebookGroupStatus.PENDING:
                match next_:
                    case DefaultNotebookGroupStatus.ACTIVE | DefaultNotebookGroupStatus.SUSPENDED:
                        return True
                return False
            case DefaultNotebookGroupStatus.ACTIVE:
                return next_ == DefaultNotebookGroupStatus.SUSPENDED or next_ == DefaultNotebookGroupStatus.CLOSED
            case DefaultNotebookGroupStatus.SUSPENDED:
                return next_ == DefaultNotebookGroupStatus.CLOSED
        return False

    def move_to(self, next_: DefaultNotebookGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.ends_at) + float(self.schema_version), 2)

    def copy(self) -> DefaultNotebookGroup:
        return DefaultNotebookGroup(
            code=self.code,
            label=self.label,
            active=self.active,
            partition=self.partition,
            external_ref=self.external_ref,
            notes=self.notes,
            ratio=self.ratio,
            column=self.column,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_notebook_group(code: str, label: str) -> DefaultNotebookGroup:
    """Starts a default notebook group in status draft."""
    return DefaultNotebookGroup(
        code=code,
        label=label,
        active=False,
        partition="",
        external_ref="",
        notes="",
        ratio=0.0,
        column="",
        schema_version=0,
        ends_at=0,
        country="",
        status=DefaultNotebookGroupStatus.DRAFT,
    )


class DefaultNotebookGroupRule(Protocol):
    """A rule a default notebook group must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookGroup) -> list[str]: ...


@dataclass
class DefaultNotebookGroupCodeLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookGroupExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookGroup) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookGroupRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultNotebookGroup) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DefaultNotebookGroupLabelLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookGroupValidator:
    """Runs every rule of a default notebook group."""

    rules: list[DefaultNotebookGroupRule]

    def validate(self, item: DefaultNotebookGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultNotebookGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_group_validator() -> DefaultNotebookGroupValidator:
    return DefaultNotebookGroupValidator(
        rules=[DefaultNotebookGroupCodeLengthRule(max_length=120), DefaultNotebookGroupExternalRefLengthRule(max_length=120), DefaultNotebookGroupRatioRangeRule(min=1.6, max=2127.5), DefaultNotebookGroupLabelLengthRule(max_length=64)],
    )


class DefaultNotebookGroupModifier(Protocol):
    """One step of the default notebook group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultNotebookGroup, value: float) -> float: ...


@dataclass
class DefaultNotebookGroupSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: DefaultNotebookGroup, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class PercentDefaultNotebookGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultNotebookGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultNotebookGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultNotebookGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultNotebookGroupEngine:
    """Runs the default notebook group steps in order and keeps a trace of each."""

    steps: list[DefaultNotebookGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultNotebookGroup) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultNotebookGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_notebook_group_engine(flags: Registry) -> DefaultNotebookGroupEngine:
    return DefaultNotebookGroupEngine(
        steps=[DefaultNotebookGroupSchemaVersionOffsetAdjuster(weight=0.31), PercentDefaultNotebookGroupAdjuster(percent=13.0), FlaggedDefaultNotebookGroupAdjuster(flags=flags, flag="default-notebook-group-global", percent=2.9)],
        trace=[],
        floor=4.8,
        ceiling=26504.2,
    )


@dataclass
class DefaultNotebookGroupView:
    """How screens and exports show a default notebook group."""

    code_text: str
    label_text: str
    active: str
    partition: str
    external_ref_text: str
    notes_text: str
    ratio: str
    column: str
    schema_version: str
    ends_at_text: str
    country: str
    status_label: str


def to_default_notebook_group_view(item: DefaultNotebookGroup) -> DefaultNotebookGroupView:
    return DefaultNotebookGroupView(
        code_text=item.code,
        label_text=truncate(item.label, 64),
        active=f"{item.active}",
        partition=item.partition,
        external_ref_text=item.external_ref,
        notes_text=item.notes,
        ratio=format(item.ratio, ".2f"),
        column=item.column,
        schema_version=str(item.schema_version),
        ends_at_text=str(item.ends_at),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_default_notebook_group_views(items: list[DefaultNotebookGroup]) -> list[DefaultNotebookGroupView]:
    views: list[DefaultNotebookGroupView] = []
    for item in items:
        views.append(to_default_notebook_group_view(item))
    return views


def sum_default_notebook_group_view(view: DefaultNotebookGroupView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_schema_version = int(view.schema_version)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_ratio + float(parsed_schema_version) + float(parsed_ends_at)


@dataclass
class DefaultNotebookGroupReport:
    """Totals of default notebook groups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_default_notebook_group_report(
    title: str,
    items: list[DefaultNotebookGroup],
    clock: Clock,
) -> DefaultNotebookGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultNotebookGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_notebook_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_notebook_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97744.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97744.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_notebook_group(score: float) -> str:
    """Names the band a default notebook group score falls in."""
    if score < 16.7:
        return "low"
    if score < 18.8:
        return "medium"
    if score < 31.0:
        return "elevated"
    return "minimal"


def probe_default_notebook_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-notebook-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_schedule_targets_for_group(items: list[BatchedScheduleTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_default_notebook_groups_from_target(items: list[BatchedScheduleTarget]) -> list[DefaultNotebookGroup]:
    out: list[DefaultNotebookGroup] = []
    for item in items:
        derived = new_default_notebook_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_default_notebook_group(item: DefaultNotebookGroup) -> str:
    return classify_tiered_schedule_threshold(item.net_load())


def summarize_weighted_export_variances_for_group(items: list[WeightedExportVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_default_notebook_groups_from_variance(items: list[WeightedExportVariance]) -> list[DefaultNotebookGroup]:
    out: list[DefaultNotebookGroup] = []
    for item in items:
        derived = new_default_notebook_group(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_default_notebook_group(item: DefaultNotebookGroup) -> str:
    return export_ledger_bucket(item.net_load())
