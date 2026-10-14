"""Cursor entries: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.review.scheduled_mapping_notice import (
    ScheduledMappingNotice,
    scheduled_mapping_notice_weight,
)
from acme_data.kit.text import normalize, truncate


class CursorEntryStatus(StrEnum):
    """Where a cursor entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CursorEntry:
    """A cursor entry. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    revision: int
    minimum: float
    limit: int
    column: str
    starts_at: int
    checksum: str
    pinned: bool
    margin: float
    status: CursorEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CursorEntryStatus) -> bool:
        match self.status:
            case CursorEntryStatus.DRAFT:
                match next_:
                    case CursorEntryStatus.SUSPENDED | CursorEntryStatus.CLOSED:
                        return True
                return False
            case CursorEntryStatus.PENDING:
                return next_ == CursorEntryStatus.SUSPENDED or next_ == CursorEntryStatus.CLOSED
            case CursorEntryStatus.ACTIVE:
                return next_ == CursorEntryStatus.SUSPENDED or next_ == CursorEntryStatus.CLOSED
            case CursorEntryStatus.SUSPENDED:
                match next_:
                    case CursorEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(self.minimum * float(self.revision), 2)

    def copy(self) -> CursorEntry:
        return CursorEntry(
            code=self.code,
            label=self.label,
            category=self.category,
            revision=self.revision,
            minimum=self.minimum,
            limit=self.limit,
            column=self.column,
            starts_at=self.starts_at,
            checksum=self.checksum,
            pinned=self.pinned,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cursor_entry(code: str, label: str) -> CursorEntry:
    """Starts a cursor entry in status draft."""
    return CursorEntry(
        code=code,
        label=label,
        category="",
        revision=0,
        minimum=0.0,
        limit=0,
        column="",
        starts_at=0,
        checksum="",
        pinned=False,
        margin=0.0,
        status=CursorEntryStatus.DRAFT,
    )


class CursorEntryRule(Protocol):
    """A rule a cursor entry must pass. Check returns its problems, or none."""

    def check(self, item: CursorEntry) -> list[str]: ...


@dataclass
class CursorEntryRequiredLabelRule:
    message: str

    def check(self, item: CursorEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorEntryPinnedGuardRule:
    limit: int

    def check(self, item: CursorEntry) -> list[str]:
        if item.pinned and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CursorEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CursorEntry) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorEntryRequiredColumnRule:
    message: str

    def check(self, item: CursorEntry) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorEntryValidator:
    """Runs every rule of a cursor entry."""

    rules: list[CursorEntryRule]

    def validate(self, item: CursorEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_entry_validator() -> CursorEntryValidator:
    return CursorEntryValidator(
        rules=[CursorEntryRequiredLabelRule(message="cursor entry needs an entry"), CursorEntryPinnedGuardRule(limit=1000), CursorEntryStartsAtRangeRule(min=80, max=86400), CursorEntryRequiredColumnRule(message="cursor entry needs this field")],
    )


@dataclass
class CursorEntryView:
    """How screens and exports show a cursor entry."""

    code: str
    label: str
    category: str
    revision: str
    minimum_text: str
    limit: str
    column: str
    starts_at_text: str
    checksum: str
    pinned: str
    margin: str
    status_label: str


def to_cursor_entry_view(item: CursorEntry) -> CursorEntryView:
    return CursorEntryView(
        code=item.code,
        label=truncate(item.label, 80),
        category=item.category,
        revision=str(item.revision),
        minimum_text=format(item.minimum, ".2f"),
        limit=str(item.limit),
        column=item.column,
        starts_at_text=str(item.starts_at),
        checksum=truncate(item.checksum, 40),
        pinned=f"{item.pinned}",
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_entry_views(items: list[CursorEntry]) -> list[CursorEntryView]:
    views: list[CursorEntryView] = []
    for item in items:
        views.append(to_cursor_entry_view(item))
    return views


def sum_cursor_entry_view(view: CursorEntryView) -> float:
    parsed_revision = int(view.revision)
    parsed_minimum = float(view.minimum_text)
    parsed_limit = int(view.limit)
    return float(parsed_revision) + parsed_minimum + float(parsed_limit)


def cursor_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_cursor_entry_code(code: str) -> str:
    """Puts a cursor entry code in its canonical CE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CE-"):
        return clean
    return f"CE-{clean.replace(' ', '-')}"


def summarize_scheduled_mapping_notices_for_entry(items: list[ScheduledMappingNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_cursor_entries_from_notice(items: list[ScheduledMappingNotice]) -> list[CursorEntry]:
    out: list[CursorEntry] = []
    for item in items:
        derived = new_cursor_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_cursor_entry(item: CursorEntry) -> float:
    return scheduled_mapping_notice_weight(3, True)
