"""Mapping entries: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingEntryStatus(StrEnum):
    """Where a mapping entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingEntry:
    """A mapping entry as the mapping team keeps it."""

    code: str
    label: str
    watermark: int
    priority: int
    source: str
    tags: list[str]
    ceiling: float
    weight: float
    external_ref: str
    status: MappingEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingEntryStatus) -> bool:
        match self.status:
            case MappingEntryStatus.DRAFT:
                match next_:
                    case MappingEntryStatus.ACTIVE | MappingEntryStatus.SUSPENDED:
                        return True
                return False
            case MappingEntryStatus.PENDING:
                return next_ == MappingEntryStatus.SUSPENDED
            case MappingEntryStatus.ACTIVE:
                match next_:
                    case MappingEntryStatus.SUSPENDED:
                        return True
                return False
            case MappingEntryStatus.SUSPENDED:
                match next_:
                    case MappingEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.priority) + float(self.watermark), 2)

    def copy(self) -> MappingEntry:
        return MappingEntry(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            priority=self.priority,
            source=self.source,
            tags=self.tags,
            ceiling=self.ceiling,
            weight=self.weight,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_mapping_entry(code: str, label: str) -> MappingEntry:
    """Starts a mapping entry in status draft."""
    return MappingEntry(
        code=code,
        label=label,
        watermark=0,
        priority=0,
        source="",
        tags=[],
        ceiling=0.0,
        weight=0.0,
        external_ref="",
        status=MappingEntryStatus.DRAFT,
    )


class MappingEntryRule(Protocol):
    """A rule a mapping entry must pass. Check returns its problems, or none."""

    def check(self, item: MappingEntry) -> list[str]: ...


@dataclass
class MappingEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: MappingEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class MappingEntryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: MappingEntry) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class MappingEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MappingEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class MappingEntryRequiredLabelRule:
    message: str

    def check(self, item: MappingEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingEntryRequiredCodeRule:
    message: str

    def check(self, item: MappingEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingEntryCodePrefixRule:
    prefix: str

    def check(self, item: MappingEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingEntryValidator:
    """Runs every rule of a mapping entry."""

    rules: list[MappingEntryRule]

    def validate(self, item: MappingEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_entry_validator() -> MappingEntryValidator:
    return MappingEntryValidator(
        rules=[MappingEntryTagsLimitRule(max_count=32, banned=["primary"]), MappingEntryCeilingRangeRule(min=1.4, max=4915.8), MappingEntryAllowedCodeRule(allowed=["regional", "pending", "strict"]), MappingEntryRequiredLabelRule(message="mapping entry needs a value"), MappingEntryRequiredCodeRule(message="mapping entry needs this field"), MappingEntryCodePrefixRule(prefix="OPS")],
    )


@dataclass
class MappingEntryView:
    """How screens and exports show a mapping entry."""

    code: str
    label: str
    watermark_text: str
    priority: str
    source: str
    ceiling: str
    weight: str
    external_ref: str
    status_label: str


def to_mapping_entry_view(item: MappingEntry) -> MappingEntryView:
    return MappingEntryView(
        code=item.code,
        label=item.label,
        watermark_text=str(item.watermark),
        priority=str(item.priority),
        source=item.source,
        ceiling=format(item.ceiling, ".2f"),
        weight=format(item.weight, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_entry_views(items: list[MappingEntry]) -> list[MappingEntryView]:
    views: list[MappingEntryView] = []
    for item in items:
        views.append(to_mapping_entry_view(item))
    return views


def sum_mapping_entry_view(view: MappingEntryView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_priority = int(view.priority)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_watermark) + float(parsed_priority) + parsed_ceiling


@dataclass
class MappingEntryReport:
    """Totals of mapping entries by source."""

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


def build_mapping_entry_report(title: str, items: list[MappingEntry], clock: Clock) -> MappingEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return MappingEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def mapping_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77736.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77736.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_mapping_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
