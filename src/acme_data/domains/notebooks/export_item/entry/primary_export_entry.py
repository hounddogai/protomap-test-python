"""Primary export entries: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class PrimaryExportEntryStatus(StrEnum):
    """Where a primary export entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryExportEntry:
    """The record of a primary export entry and its current status."""

    code: str
    label: str
    weight: float
    channel: str
    contact_email: str
    reviewer: str
    archived: bool
    limit: int
    status: PrimaryExportEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportEntryStatus) -> bool:
        match self.status:
            case PrimaryExportEntryStatus.OPEN:
                return next_ == PrimaryExportEntryStatus.IN_REVIEW
            case PrimaryExportEntryStatus.IN_REVIEW:
                return next_ == PrimaryExportEntryStatus.RESOLVED or next_ == PrimaryExportEntryStatus.REOPENED
            case PrimaryExportEntryStatus.RESOLVED:
                match next_:
                    case PrimaryExportEntryStatus.REOPENED:
                        return True
                return False
            case PrimaryExportEntryStatus.REOPENED:
                return next_ == PrimaryExportEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryExportEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(float(self.limit) - self.weight, 2)

    def copy(self) -> PrimaryExportEntry:
        return PrimaryExportEntry(
            code=self.code,
            label=self.label,
            weight=self.weight,
            channel=self.channel,
            contact_email=self.contact_email,
            reviewer=self.reviewer,
            archived=self.archived,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_export_entry(code: str, label: str) -> PrimaryExportEntry:
    """Starts a primary export entry in status open."""
    return PrimaryExportEntry(
        code=code,
        label=label,
        weight=0.0,
        channel="",
        contact_email="",
        reviewer="",
        archived=False,
        limit=0,
        status=PrimaryExportEntryStatus.OPEN,
    )


class PrimaryExportEntryRule(Protocol):
    """A rule a primary export entry must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExportEntry) -> list[str]: ...


@dataclass
class PrimaryExportEntryAllowedChannelRule:
    allowed: list[str]

    def check(self, item: PrimaryExportEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is missing"]
        return []


@dataclass
class PrimaryExportEntryRequiredCodeRule:
    message: str

    def check(self, item: PrimaryExportEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportEntryCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryExportEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryExportEntryLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryExportEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportEntryRequiredChannelRule:
    message: str

    def check(self, item: PrimaryExportEntry) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportEntryValidator:
    """Runs every rule of a primary export entry."""

    rules: list[PrimaryExportEntryRule]

    def validate(self, item: PrimaryExportEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExportEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExportEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_export_entry_validator() -> PrimaryExportEntryValidator:
    return PrimaryExportEntryValidator(
        rules=[PrimaryExportEntryAllowedChannelRule(allowed=[]), PrimaryExportEntryRequiredCodeRule(message="primary export entry needs a value"), PrimaryExportEntryCodePrefixRule(prefix="REF"), PrimaryExportEntryLabelLengthRule(max_length=120), PrimaryExportEntryRequiredChannelRule(message="primary export entry needs this field")],
    )


def merge_primary_export_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_export_entry_code(code: str) -> str:
    """Puts a primary export entry code in its canonical PEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEE-"):
        return clean
    return f"PEE-{clean.replace(' ', '-')}"


def primary_export_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
