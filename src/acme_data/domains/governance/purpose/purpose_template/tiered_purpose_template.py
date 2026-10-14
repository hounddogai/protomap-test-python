"""Tiered purpose templates: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredPurposeTemplateStatus(StrEnum):
    """Where a tiered purpose template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredPurposeTemplate:
    """A tiered purpose template. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    bytes_scanned: int
    locale: str
    discount: float
    checksum: str
    status: TieredPurposeTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPurposeTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredPurposeTemplateStatus) -> bool:
        match self.status:
            case TieredPurposeTemplateStatus.CREATED:
                return next_ == TieredPurposeTemplateStatus.VALIDATED or next_ == TieredPurposeTemplateStatus.PUBLISHED
            case TieredPurposeTemplateStatus.VALIDATED:
                match next_:
                    case TieredPurposeTemplateStatus.PUBLISHED | TieredPurposeTemplateStatus.RETIRED:
                        return True
                return False
            case TieredPurposeTemplateStatus.PUBLISHED:
                match next_:
                    case TieredPurposeTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPurposeTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered purpose template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.discount, 2)

    def copy(self) -> TieredPurposeTemplate:
        return TieredPurposeTemplate(
            code=self.code,
            name=self.name,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            locale=self.locale,
            discount=self.discount,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_purpose_template(code: str, name: str) -> TieredPurposeTemplate:
    """Starts a tiered purpose template in status created."""
    return TieredPurposeTemplate(
        code=code,
        name=name,
        notes="",
        bytes_scanned=0,
        locale="",
        discount=0.0,
        checksum="",
        status=TieredPurposeTemplateStatus.CREATED,
    )


class TieredPurposeTemplateRule(Protocol):
    """A rule a tiered purpose template must pass. Check returns its problems, or none."""

    def check(self, item: TieredPurposeTemplate) -> list[str]: ...


@dataclass
class TieredPurposeTemplateRequiredNotesRule:
    message: str

    def check(self, item: TieredPurposeTemplate) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPurposeTemplateDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TieredPurposeTemplate) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredPurposeTemplateNotesLengthRule:
    max_length: int

    def check(self, item: TieredPurposeTemplate) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPurposeTemplateValidator:
    """Runs every rule of a tiered purpose template."""

    rules: list[TieredPurposeTemplateRule]

    def validate(self, item: TieredPurposeTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPurposeTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPurposeTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_purpose_template_validator() -> TieredPurposeTemplateValidator:
    return TieredPurposeTemplateValidator(
        rules=[TieredPurposeTemplateRequiredNotesRule(message="tiered purpose template needs this field"), TieredPurposeTemplateDiscountRangeRule(min=4.9, max=1945.5), TieredPurposeTemplateNotesLengthRule(max_length=86400)],
    )


@dataclass
class TieredPurposeTemplateView:
    """How screens and exports show a tiered purpose template."""

    code: str
    name: str
    notes: str
    bytes_scanned: str
    locale: str
    discount: str
    checksum: str
    status_label: str


def to_tiered_purpose_template_view(item: TieredPurposeTemplate) -> TieredPurposeTemplateView:
    return TieredPurposeTemplateView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 64),
        notes=truncate(item.notes, 120),
        bytes_scanned=str(item.bytes_scanned),
        locale=item.locale,
        discount=format(item.discount, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_purpose_template_views(items: list[TieredPurposeTemplate]) -> list[TieredPurposeTemplateView]:
    views: list[TieredPurposeTemplateView] = []
    for item in items:
        views.append(to_tiered_purpose_template_view(item))
    return views


def sum_tiered_purpose_template_view(view: TieredPurposeTemplateView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_discount = float(view.discount)
    return float(parsed_bytes_scanned) + parsed_discount


@dataclass
class TieredPurposeTemplateReport:
    """Totals of tiered purpose templates by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_tiered_purpose_template_report(
    title: str,
    items: list[TieredPurposeTemplate],
    clock: Clock,
) -> TieredPurposeTemplateReport:
    groups: dict[str, list[TieredPurposeTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredPurposeTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return TieredPurposeTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_purpose_template(score: float) -> str:
    """Names the band a tiered purpose template score falls in."""
    if score < 19.0:
        return "low"
    if score < 76.7:
        return "elevated"
    return "watch"


def tiered_purpose_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_purpose_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
