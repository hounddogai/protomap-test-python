"""Variant mappings: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class VariantMappingStatus(StrEnum):
    """Where a variant mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class VariantMapping:
    """A variant mapping as the variant team keeps it."""

    code: str
    label: str
    batch_size: int
    external_ref: str
    ceiling: float
    currency: str
    locale: str
    description: str
    country: str
    attempts: int
    status: VariantMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: VariantMappingStatus) -> bool:
        match self.status:
            case VariantMappingStatus.DRAFT:
                return next_ == VariantMappingStatus.CLOSED
            case VariantMappingStatus.PENDING:
                return next_ == VariantMappingStatus.ACTIVE or next_ == VariantMappingStatus.SUSPENDED
            case VariantMappingStatus.ACTIVE:
                match next_:
                    case VariantMappingStatus.SUSPENDED:
                        return True
                return False
            case VariantMappingStatus.SUSPENDED:
                return next_ == VariantMappingStatus.CLOSED
        return False

    def move_to(self, next_: VariantMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'variant mapping'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.attempts) - float(self.batch_size), 2)

    def copy(self) -> VariantMapping:
        return VariantMapping(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            currency=self.currency,
            locale=self.locale,
            description=self.description,
            country=self.country,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_variant_mapping(code: str, label: str) -> VariantMapping:
    """Starts a variant mapping in status draft."""
    return VariantMapping(
        code=code,
        label=label,
        batch_size=0,
        external_ref="",
        ceiling=0.0,
        currency="",
        locale="",
        description="",
        country="",
        attempts=0,
        status=VariantMappingStatus.DRAFT,
    )


class VariantMappingRule(Protocol):
    """A rule a variant mapping must pass. Check returns its problems, or none."""

    def check(self, item: VariantMapping) -> list[str]: ...


@dataclass
class VariantMappingAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: VariantMapping) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class VariantMappingCeilingRangeRule:
    min: float
    max: float

    def check(self, item: VariantMapping) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantMappingRequiredCodeRule:
    message: str

    def check(self, item: VariantMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantMappingExternalRefLengthRule:
    max_length: int

    def check(self, item: VariantMapping) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantMappingRequiredLabelRule:
    message: str

    def check(self, item: VariantMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantMappingValidator:
    """Runs every rule of a variant mapping."""

    rules: list[VariantMappingRule]

    def validate(self, item: VariantMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_mapping_validator() -> VariantMappingValidator:
    return VariantMappingValidator(
        rules=[VariantMappingAttemptsRangeRule(min=64, max=64), VariantMappingCeilingRangeRule(min=8.7, max=4886.5), VariantMappingRequiredCodeRule(message="variant mapping needs this field"), VariantMappingExternalRefLengthRule(max_length=120), VariantMappingRequiredLabelRule(message="variant mapping needs an entry")],
    )


@dataclass
class VariantMappingReport:
    """Totals of variant mappings by locale."""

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


def build_variant_mapping_report(title: str, items: list[VariantMapping], clock: Clock) -> VariantMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return VariantMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def variant_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def variant_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_variant_mapping_code(code: str) -> str:
    """Puts a variant mapping code in its canonical VM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VM-"):
        return clean
    return f"VM-{clean.replace(' ', '-')}"
