"""Lenient schema quotas: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientSchemaQuotaStatus(StrEnum):
    """Where a lenient schema quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientSchemaQuota:
    """The record of a lenient schema quota and its current status."""

    code: str
    name: str
    row_count: int
    region: str
    model_id: str
    summary: str
    status: LenientSchemaQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaQuotaStatus) -> bool:
        match self.status:
            case LenientSchemaQuotaStatus.REQUESTED:
                match next_:
                    case LenientSchemaQuotaStatus.GRANTED | LenientSchemaQuotaStatus.REVOKED:
                        return True
                return False
            case LenientSchemaQuotaStatus.GRANTED:
                return next_ == LenientSchemaQuotaStatus.EXPIRED
            case LenientSchemaQuotaStatus.REVOKED:
                match next_:
                    case LenientSchemaQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSchemaQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> LenientSchemaQuota:
        return LenientSchemaQuota(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            region=self.region,
            model_id=self.model_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_schema_quota(code: str, name: str) -> LenientSchemaQuota:
    """Starts a lenient schema quota in status requested."""
    return LenientSchemaQuota(
        code=code,
        name=name,
        row_count=0,
        region="",
        model_id="",
        summary="",
        status=LenientSchemaQuotaStatus.REQUESTED,
    )


class LenientSchemaQuotaRule(Protocol):
    """A rule a lenient schema quota must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaQuota) -> list[str]: ...


@dataclass
class LenientSchemaQuotaRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientSchemaQuota) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LenientSchemaQuotaCodeLengthRule:
    max_length: int

    def check(self, item: LenientSchemaQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaQuotaRequiredModelIdRule:
    message: str

    def check(self, item: LenientSchemaQuota) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaQuotaValidator:
    """Runs every rule of a lenient schema quota."""

    rules: list[LenientSchemaQuotaRule]

    def validate(self, item: LenientSchemaQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSchemaQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_quota_validator() -> LenientSchemaQuotaValidator:
    return LenientSchemaQuotaValidator(
        rules=[LenientSchemaQuotaRowCountRangeRule(min=255, max=255), LenientSchemaQuotaCodeLengthRule(max_length=64), LenientSchemaQuotaRequiredModelIdRule(message="lenient schema quota needs a value")],
    )


@dataclass
class LenientSchemaQuotaReport:
    """Totals of lenient schema quotas by region."""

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


def build_lenient_schema_quota_report(
    title: str,
    items: list[LenientSchemaQuota],
    clock: Clock,
) -> LenientSchemaQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientSchemaQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_schema_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_schema_quota_code(code: str) -> str:
    """Puts a lenient schema quota code in its canonical LSQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSQ-"):
        return clean
    return f"LSQ-{clean.replace(' ', '-')}"


def lenient_schema_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17207.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17207.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_schema_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
