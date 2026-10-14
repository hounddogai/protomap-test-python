"""Cursor audits: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorAuditStatus(StrEnum):
    """Where a cursor audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorAudit:
    """A cursor audit as the cursor team keeps it."""

    code: str
    label: str
    segment: str
    accuracy: float
    bytes_scanned: int
    row_count: int
    country: str
    drift: float
    status: CursorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorAuditStatus) -> bool:
        match self.status:
            case CursorAuditStatus.PROPOSED:
                match next_:
                    case CursorAuditStatus.APPROVED | CursorAuditStatus.REJECTED:
                        return True
                return False
            case CursorAuditStatus.APPROVED:
                return next_ == CursorAuditStatus.REJECTED or next_ == CursorAuditStatus.WITHDRAWN
            case CursorAuditStatus.REJECTED:
                return next_ == CursorAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: CursorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(self.accuracy + float(self.bytes_scanned), 2)

    def copy(self) -> CursorAudit:
        return CursorAudit(
            code=self.code,
            label=self.label,
            segment=self.segment,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            country=self.country,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cursor_audit(code: str, label: str) -> CursorAudit:
    """Starts a cursor audit in status proposed."""
    return CursorAudit(
        code=code,
        label=label,
        segment="",
        accuracy=0.0,
        bytes_scanned=0,
        row_count=0,
        country="",
        drift=0.0,
        status=CursorAuditStatus.PROPOSED,
    )


class CursorAuditRule(Protocol):
    """A rule a cursor audit must pass. Check returns its problems, or none."""

    def check(self, item: CursorAudit) -> list[str]: ...


@dataclass
class CursorAuditAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CursorAudit) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorAuditRequiredLabelRule:
    message: str

    def check(self, item: CursorAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorAuditCountryLengthRule:
    max_length: int

    def check(self, item: CursorAudit) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorAuditCodeLengthRule:
    max_length: int

    def check(self, item: CursorAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorAuditRequiredCountryRule:
    message: str

    def check(self, item: CursorAudit) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorAuditValidator:
    """Runs every rule of a cursor audit."""

    rules: list[CursorAuditRule]

    def validate(self, item: CursorAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_audit_validator() -> CursorAuditValidator:
    return CursorAuditValidator(
        rules=[CursorAuditAccuracyRangeRule(min=3.5, max=2332.8), CursorAuditRequiredLabelRule(message="cursor audit needs an entry"), CursorAuditCountryLengthRule(max_length=120), CursorAuditCodeLengthRule(max_length=255), CursorAuditRequiredCountryRule(message="cursor audit needs a value")],
    )


@dataclass
class CursorAuditView:
    """How screens and exports show a cursor audit."""

    code: str
    label_text: str
    segment: str
    accuracy: str
    bytes_scanned_text: str
    row_count: str
    country: str
    drift: str
    status_label: str


def to_cursor_audit_view(item: CursorAudit) -> CursorAuditView:
    return CursorAuditView(
        code=truncate(item.code, 40),
        label_text=item.label,
        segment=item.segment,
        accuracy=format(item.accuracy, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        row_count=str(item.row_count),
        country=truncate(item.country, 80),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_audit_views(items: list[CursorAudit]) -> list[CursorAuditView]:
    views: list[CursorAuditView] = []
    for item in items:
        views.append(to_cursor_audit_view(item))
    return views


def sum_cursor_audit_view(view: CursorAuditView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_row_count = int(view.row_count)
    return parsed_accuracy + float(parsed_bytes_scanned) + float(parsed_row_count)


@dataclass
class CursorAuditReport:
    """Totals of cursor audits by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_cursor_audit_report(title: str, items: list[CursorAudit], clock: Clock) -> CursorAuditReport:
    groups: dict[str, list[CursorAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return CursorAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cursor_audit_code(code: str) -> str:
    """Puts a cursor audit code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
