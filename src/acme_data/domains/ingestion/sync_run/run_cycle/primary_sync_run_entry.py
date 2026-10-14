"""Primary sync run entries: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.template.connector_template import normalize_connector_template_code
from acme_data.domains.ingestion.connector.template.legacy_connector_template import LegacyConnectorTemplate
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class PrimarySyncRunEntryStatus(StrEnum):
    """Where a primary sync run entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimarySyncRunEntry:
    """A primary sync run entry as the sync run team keeps it."""

    code: str
    name: str
    tags: list[str]
    margin: float
    created_at: int
    freshness_hours: int
    status: PrimarySyncRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySyncRunEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimarySyncRunEntryStatus) -> bool:
        match self.status:
            case PrimarySyncRunEntryStatus.REQUESTED:
                return next_ == PrimarySyncRunEntryStatus.REVOKED or next_ == PrimarySyncRunEntryStatus.EXPIRED
            case PrimarySyncRunEntryStatus.GRANTED:
                match next_:
                    case PrimarySyncRunEntryStatus.REVOKED | PrimarySyncRunEntryStatus.EXPIRED:
                        return True
                return False
            case PrimarySyncRunEntryStatus.REVOKED:
                return next_ == PrimarySyncRunEntryStatus.EXPIRED
        return False

    def move_to(self, next_: PrimarySyncRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary sync run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.created_at) + float(self.freshness_hours), 2)

    def copy(self) -> PrimarySyncRunEntry:
        return PrimarySyncRunEntry(
            code=self.code,
            name=self.name,
            tags=self.tags,
            margin=self.margin,
            created_at=self.created_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_sync_run_entry(code: str, name: str) -> PrimarySyncRunEntry:
    """Starts a primary sync run entry in status requested."""
    return PrimarySyncRunEntry(
        code=code,
        name=name,
        tags=[],
        margin=0.0,
        created_at=0,
        freshness_hours=0,
        status=PrimarySyncRunEntryStatus.REQUESTED,
    )


class PrimarySyncRunEntryRule(Protocol):
    """A rule a primary sync run entry must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySyncRunEntry) -> list[str]: ...


@dataclass
class PrimarySyncRunEntryCodePrefixRule:
    prefix: str

    def check(self, item: PrimarySyncRunEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimarySyncRunEntryCodeLengthRule:
    max_length: int

    def check(self, item: PrimarySyncRunEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySyncRunEntryCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimarySyncRunEntry) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySyncRunEntryValidator:
    """Runs every rule of a primary sync run entry."""

    rules: list[PrimarySyncRunEntryRule]

    def validate(self, item: PrimarySyncRunEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySyncRunEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySyncRunEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_sync_run_entry_validator() -> PrimarySyncRunEntryValidator:
    return PrimarySyncRunEntryValidator(
        rules=[PrimarySyncRunEntryCodePrefixRule(prefix="Q"), PrimarySyncRunEntryCodeLengthRule(max_length=80), PrimarySyncRunEntryCreatedAtRangeRule(min=255, max=86400)],
    )


@dataclass
class PrimarySyncRunEntryView:
    """How screens and exports show a primary sync run entry."""

    code: str
    name: str
    margin: str
    created_at_text: str
    freshness_hours_text: str
    status_label: str


def to_primary_sync_run_entry_view(item: PrimarySyncRunEntry) -> PrimarySyncRunEntryView:
    return PrimarySyncRunEntryView(
        code=item.code,
        name=item.name,
        margin=format(item.margin, ".2f"),
        created_at_text=str(item.created_at),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_primary_sync_run_entry_views(items: list[PrimarySyncRunEntry]) -> list[PrimarySyncRunEntryView]:
    views: list[PrimarySyncRunEntryView] = []
    for item in items:
        views.append(to_primary_sync_run_entry_view(item))
    return views


def sum_primary_sync_run_entry_view(view: PrimarySyncRunEntryView) -> float:
    parsed_margin = float(view.margin)
    parsed_created_at = int(view.created_at_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_margin + float(parsed_created_at) + float(parsed_freshness_hours)


def primary_sync_run_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_primary_sync_run_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_connector_templates_for_entry(items: list[LegacyConnectorTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_sync_run_entries_from_template(
    items: list[LegacyConnectorTemplate],
) -> list[PrimarySyncRunEntry]:
    out: list[PrimarySyncRunEntry] = []
    for item in items:
        derived = new_primary_sync_run_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_primary_sync_run_entry(item: PrimarySyncRunEntry) -> str:
    return normalize_connector_template_code(item.code)
