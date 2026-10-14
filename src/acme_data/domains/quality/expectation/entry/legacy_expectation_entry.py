"""Legacy expectation entries: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.item.global_rule_set_threshold import GlobalRuleSetThreshold
from acme_data.domains.quality.rule_set.item.rule_set_batch import classify_rule_set_batch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyExpectationEntryStatus(StrEnum):
    """Where a legacy expectation entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyExpectationEntry:
    """One legacy expectation entry, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    schema_version: int
    owner_id: str
    ends_at: int
    title: str
    status: LegacyExpectationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExpectationEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyExpectationEntryStatus) -> bool:
        match self.status:
            case LegacyExpectationEntryStatus.DRAFT:
                return next_ == LegacyExpectationEntryStatus.PENDING or next_ == LegacyExpectationEntryStatus.SUSPENDED
            case LegacyExpectationEntryStatus.PENDING:
                match next_:
                    case LegacyExpectationEntryStatus.ACTIVE:
                        return True
                return False
            case LegacyExpectationEntryStatus.ACTIVE:
                match next_:
                    case LegacyExpectationEntryStatus.SUSPENDED:
                        return True
                return False
            case LegacyExpectationEntryStatus.SUSPENDED:
                return next_ == LegacyExpectationEntryStatus.CLOSED
        return False

    def move_to(self, next_: LegacyExpectationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy expectation entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(float(self.schema_version) + float(self.starts_at), 2)

    def copy(self) -> LegacyExpectationEntry:
        return LegacyExpectationEntry(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_expectation_entry(code: str, label: str) -> LegacyExpectationEntry:
    """Starts a legacy expectation entry in status draft."""
    return LegacyExpectationEntry(
        code=code,
        label=label,
        starts_at=0,
        schema_version=0,
        owner_id="",
        ends_at=0,
        title="",
        status=LegacyExpectationEntryStatus.DRAFT,
    )


class LegacyExpectationEntryRule(Protocol):
    """A rule a legacy expectation entry must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExpectationEntry) -> list[str]: ...


@dataclass
class LegacyExpectationEntryWindowRule:
    max_span: int

    def check(self, item: LegacyExpectationEntry) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class LegacyExpectationEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyExpectationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class LegacyExpectationEntryRequiredTitleRule:
    message: str

    def check(self, item: LegacyExpectationEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExpectationEntryRequiredLabelRule:
    message: str

    def check(self, item: LegacyExpectationEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExpectationEntryLabelLengthRule:
    max_length: int

    def check(self, item: LegacyExpectationEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExpectationEntryValidator:
    """Runs every rule of a legacy expectation entry."""

    rules: list[LegacyExpectationEntryRule]

    def validate(self, item: LegacyExpectationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExpectationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExpectationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_expectation_entry_validator() -> LegacyExpectationEntryValidator:
    return LegacyExpectationEntryValidator(
        rules=[LegacyExpectationEntryWindowRule(max_span=120), LegacyExpectationEntryAllowedTitleRule(allowed=["adaptive"]), LegacyExpectationEntryRequiredTitleRule(message="legacy expectation entry needs a value"), LegacyExpectationEntryRequiredLabelRule(message="legacy expectation entry needs a value"), LegacyExpectationEntryLabelLengthRule(max_length=120)],
    )


@dataclass
class LegacyExpectationEntryView:
    """How screens and exports show a legacy expectation entry."""

    code: str
    label: str
    starts_at_text: str
    schema_version_text: str
    owner_id_text: str
    ends_at_text: str
    title: str
    status_label: str


def to_legacy_expectation_entry_view(item: LegacyExpectationEntry) -> LegacyExpectationEntryView:
    return LegacyExpectationEntryView(
        code=truncate(item.code, 40),
        label=item.label,
        starts_at_text=str(item.starts_at),
        schema_version_text=str(item.schema_version),
        owner_id_text=item.owner_id,
        ends_at_text=str(item.ends_at),
        title=truncate(item.title, 120),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_expectation_entry_views(items: list[LegacyExpectationEntry]) -> list[LegacyExpectationEntryView]:
    views: list[LegacyExpectationEntryView] = []
    for item in items:
        views.append(to_legacy_expectation_entry_view(item))
    return views


def sum_legacy_expectation_entry_view(view: LegacyExpectationEntryView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_schema_version = int(view.schema_version_text)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_starts_at) + float(parsed_schema_version) + float(parsed_ends_at)


@dataclass
class LegacyExpectationEntryReport:
    """Totals of legacy expectation entries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_expectation_entry_report(
    title: str,
    items: list[LegacyExpectationEntry],
    clock: Clock,
) -> LegacyExpectationEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyExpectationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_expectation_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_expectation_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_legacy_expectation_entry_code(code: str) -> str:
    """Puts a legacy expectation entry code in its canonical LEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEE-"):
        return clean
    return f"LEE-{clean.replace(' ', '-')}"


def summarize_global_rule_set_thresholds_for_entry(items: list[GlobalRuleSetThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_expectation_entries_from_threshold(
    items: list[GlobalRuleSetThreshold],
) -> list[LegacyExpectationEntry]:
    out: list[LegacyExpectationEntry] = []
    for item in items:
        derived = new_legacy_expectation_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_legacy_expectation_entry(item: LegacyExpectationEntry) -> str:
    return classify_rule_set_batch(item.net_value())
