"""Purpose variances: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeVarianceStatus(StrEnum):
    """Where a purpose variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeVariance:
    """A purpose variance as the purpose team keeps it."""

    code: str
    label: str
    active: bool
    region: str
    discount: float
    sequence: int
    archived: bool
    status: PurposeVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeVarianceStatus) -> bool:
        match self.status:
            case PurposeVarianceStatus.REQUESTED:
                return next_ == PurposeVarianceStatus.GRANTED or next_ == PurposeVarianceStatus.REVOKED
            case PurposeVarianceStatus.GRANTED:
                match next_:
                    case PurposeVarianceStatus.REVOKED | PurposeVarianceStatus.EXPIRED:
                        return True
                return False
            case PurposeVarianceStatus.REVOKED:
                match next_:
                    case PurposeVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(self.discount + float(self.sequence), 2)

    def copy(self) -> PurposeVariance:
        return PurposeVariance(
            code=self.code,
            label=self.label,
            active=self.active,
            region=self.region,
            discount=self.discount,
            sequence=self.sequence,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_purpose_variance(code: str, label: str) -> PurposeVariance:
    """Starts a purpose variance in status requested."""
    return PurposeVariance(
        code=code,
        label=label,
        active=False,
        region="",
        discount=0.0,
        sequence=0,
        archived=False,
        status=PurposeVarianceStatus.REQUESTED,
    )


class PurposeVarianceRule(Protocol):
    """A rule a purpose variance must pass. Check returns its problems, or none."""

    def check(self, item: PurposeVariance) -> list[str]: ...


@dataclass
class PurposeVarianceCodePrefixRule:
    prefix: str

    def check(self, item: PurposeVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeVarianceLabelLengthRule:
    max_length: int

    def check(self, item: PurposeVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeVarianceActiveGuardRule:
    limit: float

    def check(self, item: PurposeVariance) -> list[str]:
        if item.active and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while active"]
        return []


@dataclass
class PurposeVarianceRequiredCodeRule:
    message: str

    def check(self, item: PurposeVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeVarianceCodeLengthRule:
    max_length: int

    def check(self, item: PurposeVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeVarianceRegionLengthRule:
    max_length: int

    def check(self, item: PurposeVariance) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeVarianceValidator:
    """Runs every rule of a purpose variance."""

    rules: list[PurposeVarianceRule]

    def validate(self, item: PurposeVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_variance_validator() -> PurposeVarianceValidator:
    return PurposeVarianceValidator(
        rules=[PurposeVarianceCodePrefixRule(prefix="Q"), PurposeVarianceLabelLengthRule(max_length=86400), PurposeVarianceActiveGuardRule(limit=4.3), PurposeVarianceRequiredCodeRule(message="purpose variance needs this field"), PurposeVarianceCodeLengthRule(max_length=16), PurposeVarianceRegionLengthRule(max_length=64)],
    )


@dataclass
class PurposeVarianceView:
    """How screens and exports show a purpose variance."""

    code: str
    label: str
    active_text: str
    region: str
    discount: str
    sequence_text: str
    archived_text: str
    status_label: str


def to_purpose_variance_view(item: PurposeVariance) -> PurposeVarianceView:
    return PurposeVarianceView(
        code=item.code,
        label=item.label,
        active_text=f"{item.active}",
        region=item.region,
        discount=format(item.discount, ".2f"),
        sequence_text=str(item.sequence),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_purpose_variance_views(items: list[PurposeVariance]) -> list[PurposeVarianceView]:
    views: list[PurposeVarianceView] = []
    for item in items:
        views.append(to_purpose_variance_view(item))
    return views


def sum_purpose_variance_view(view: PurposeVarianceView) -> float:
    parsed_discount = float(view.discount)
    parsed_sequence = int(view.sequence_text)
    return parsed_discount + float(parsed_sequence)


@dataclass
class PurposeVarianceReport:
    """Totals of purpose variances by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_purpose_variance_report(title: str, items: list[PurposeVariance], clock: Clock) -> PurposeVarianceReport:
    groups: dict[str, list[PurposeVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return PurposeVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def purpose_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82827.0:
            break
        spent += amount
        accepted += 1
    return accepted


def purpose_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_purpose_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_purpose_variance_code(code: str) -> str:
    """Puts a purpose variance code in its canonical PV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PV-"):
        return clean
    return f"PV-{clean.replace(' ', '-')}"
