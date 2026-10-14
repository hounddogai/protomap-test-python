"""Cursor bundles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorBundleStatus(StrEnum):
    """Where a cursor bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CursorBundle:
    """One cursor bundle, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    active: bool
    summary: str
    attributes: dict[str, str]
    amount: float
    status: CursorBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CursorBundleStatus) -> bool:
        match self.status:
            case CursorBundleStatus.REQUESTED:
                match next_:
                    case CursorBundleStatus.EXPIRED:
                        return True
                return False
            case CursorBundleStatus.GRANTED:
                match next_:
                    case CursorBundleStatus.EXPIRED:
                        return True
                return False
            case CursorBundleStatus.REVOKED:
                match next_:
                    case CursorBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CursorBundle:
        return CursorBundle(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            active=self.active,
            summary=self.summary,
            attributes=self.attributes,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cursor_bundle(code: str, title: str) -> CursorBundle:
    """Starts a cursor bundle in status requested."""
    return CursorBundle(
        code=code,
        title=title,
        checksum="",
        active=False,
        summary="",
        attributes={},
        amount=0.0,
        status=CursorBundleStatus.REQUESTED,
    )


class CursorBundleRule(Protocol):
    """A rule a cursor bundle must pass. Check returns its problems, or none."""

    def check(self, item: CursorBundle) -> list[str]: ...


@dataclass
class CursorBundleRequiredSummaryRule:
    message: str

    def check(self, item: CursorBundle) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBundleCodePrefixRule:
    prefix: str

    def check(self, item: CursorBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorBundleRequiredCodeRule:
    message: str

    def check(self, item: CursorBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorBundleChecksumLengthRule:
    max_length: int

    def check(self, item: CursorBundle) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorBundleAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: CursorBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is too long"]
        return []


@dataclass
class CursorBundleValidator:
    """Runs every rule of a cursor bundle."""

    rules: list[CursorBundleRule]

    def validate(self, item: CursorBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_bundle_validator() -> CursorBundleValidator:
    return CursorBundleValidator(
        rules=[CursorBundleRequiredSummaryRule(message="cursor bundle needs an entry"), CursorBundleCodePrefixRule(prefix="OPS"), CursorBundleRequiredCodeRule(message="cursor bundle needs an entry"), CursorBundleChecksumLengthRule(max_length=16), CursorBundleAllowedSummaryRule(allowed=["lenient"])],
    )


@dataclass
class CursorBundleView:
    """How screens and exports show a cursor bundle."""

    code_text: str
    title: str
    checksum: str
    active: str
    summary: str
    amount: str
    status_label: str


def to_cursor_bundle_view(item: CursorBundle) -> CursorBundleView:
    return CursorBundleView(
        code_text=item.code,
        title=item.title,
        checksum=item.checksum,
        active=f"{item.active}",
        summary=item.summary,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_bundle_views(items: list[CursorBundle]) -> list[CursorBundleView]:
    views: list[CursorBundleView] = []
    for item in items:
        views.append(to_cursor_bundle_view(item))
    return views


def sum_cursor_bundle_view(view: CursorBundleView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class CursorBundleReport:
    """Totals of cursor bundles by title."""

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


def build_cursor_bundle_report(title: str, items: list[CursorBundle], clock: Clock) -> CursorBundleReport:
    groups: dict[str, list[CursorBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CursorBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_cursor_bundle(score: float) -> str:
    """Names the band a cursor bundle score falls in."""
    if score < 5.2:
        return "critical"
    if score < 28.5:
        return "medium"
    if score < 71.9:
        return "high"
    return "low"


def normalize_cursor_bundle_code(code: str) -> str:
    """Puts a cursor bundle code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"
