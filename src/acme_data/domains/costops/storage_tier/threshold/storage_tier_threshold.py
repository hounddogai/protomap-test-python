"""Storage tier thresholds: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierThresholdStatus(StrEnum):
    """Where a storage tier threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierThreshold:
    """One storage tier threshold, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    margin: float
    description: str
    minimum: float
    attributes: dict[str, str]
    notes: str
    contact_email: str
    column: str
    label: str
    status: StorageTierThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierThresholdStatus) -> bool:
        match self.status:
            case StorageTierThresholdStatus.IDLE:
                return next_ == StorageTierThresholdStatus.DRAINING
            case StorageTierThresholdStatus.WARMING:
                match next_:
                    case StorageTierThresholdStatus.READY | StorageTierThresholdStatus.DRAINING:
                        return True
                return False
            case StorageTierThresholdStatus.READY:
                return next_ == StorageTierThresholdStatus.STOPPED
            case StorageTierThresholdStatus.DRAINING:
                return next_ == StorageTierThresholdStatus.STOPPED
        return False

    def move_to(self, next_: StorageTierThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'storage tier threshold'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(self.margin * self.drift, 2)

    def copy(self) -> StorageTierThreshold:
        return StorageTierThreshold(
            code=self.code,
            name=self.name,
            drift=self.drift,
            margin=self.margin,
            description=self.description,
            minimum=self.minimum,
            attributes=self.attributes,
            notes=self.notes,
            contact_email=self.contact_email,
            column=self.column,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_threshold(code: str, name: str) -> StorageTierThreshold:
    """Starts a storage tier threshold in status idle."""
    return StorageTierThreshold(
        code=code,
        name=name,
        drift=0.0,
        margin=0.0,
        description="",
        minimum=0.0,
        attributes={},
        notes="",
        contact_email="",
        column="",
        label="",
        status=StorageTierThresholdStatus.IDLE,
    )


class StorageTierThresholdRule(Protocol):
    """A rule a storage tier threshold must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierThreshold) -> list[str]: ...


@dataclass
class StorageTierThresholdMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierThreshold) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierThresholdNameLengthRule:
    max_length: int

    def check(self, item: StorageTierThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierThresholdRequiredNameRule:
    message: str

    def check(self, item: StorageTierThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierThresholdValidator:
    """Runs every rule of a storage tier threshold."""

    rules: list[StorageTierThresholdRule]

    def validate(self, item: StorageTierThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_threshold_validator() -> StorageTierThresholdValidator:
    return StorageTierThresholdValidator(
        rules=[StorageTierThresholdMinimumRangeRule(min=8.3, max=2855.6), StorageTierThresholdNameLengthRule(max_length=64), StorageTierThresholdRequiredNameRule(message="storage tier threshold needs an entry")],
    )


@dataclass
class StorageTierThresholdView:
    """How screens and exports show a storage tier threshold."""

    code_text: str
    name_text: str
    drift: str
    margin: str
    description: str
    minimum: str
    notes: str
    contact_email: str
    column: str
    label: str
    status_label: str


def to_storage_tier_threshold_view(item: StorageTierThreshold) -> StorageTierThresholdView:
    return StorageTierThresholdView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        drift=format(item.drift, ".2f"),
        margin=format(item.margin, ".2f"),
        description=item.description,
        minimum=format(item.minimum, ".2f"),
        notes=item.notes,
        contact_email=item.contact_email,
        column=truncate(item.column, 80),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_threshold_views(items: list[StorageTierThreshold]) -> list[StorageTierThresholdView]:
    views: list[StorageTierThresholdView] = []
    for item in items:
        views.append(to_storage_tier_threshold_view(item))
    return views


def sum_storage_tier_threshold_view(view: StorageTierThresholdView) -> float:
    parsed_drift = float(view.drift)
    parsed_margin = float(view.margin)
    parsed_minimum = float(view.minimum)
    return parsed_drift + parsed_margin + parsed_minimum


@dataclass
class StorageTierThresholdReport:
    """Totals of storage tier thresholds by name."""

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


def build_storage_tier_threshold_report(
    title: str,
    items: list[StorageTierThreshold],
    clock: Clock,
) -> StorageTierThresholdReport:
    groups: dict[str, list[StorageTierThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return StorageTierThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_storage_tier_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_storage_tier_threshold(score: float) -> str:
    """Names the band a storage tier threshold score falls in."""
    if score < 46.2:
        return "watch"
    if score < 90.9:
        return "ok"
    return "minimal"
