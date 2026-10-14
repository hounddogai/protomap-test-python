"""Variant requests: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class VariantRequestStatus(StrEnum):
    """Where a variant request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class VariantRequest:
    """A variant request. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    freshness_hours: int
    retries: int
    row_count: int
    score: float
    reviewer: str
    grace_days: int
    bytes_scanned: int
    accuracy: float
    status: VariantRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: VariantRequestStatus) -> bool:
        match self.status:
            case VariantRequestStatus.PROPOSED:
                return next_ == VariantRequestStatus.REJECTED or next_ == VariantRequestStatus.WITHDRAWN
            case VariantRequestStatus.APPROVED:
                return next_ == VariantRequestStatus.REJECTED or next_ == VariantRequestStatus.WITHDRAWN
            case VariantRequestStatus.REJECTED:
                return next_ == VariantRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: VariantRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.freshness_hours) * self.score, 2)

    def copy(self) -> VariantRequest:
        return VariantRequest(
            code=self.code,
            name=self.name,
            budget=self.budget,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            row_count=self.row_count,
            score=self.score,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_variant_request(code: str, name: str) -> VariantRequest:
    """Starts a variant request in status proposed."""
    return VariantRequest(
        code=code,
        name=name,
        budget=0.0,
        freshness_hours=0,
        retries=0,
        row_count=0,
        score=0.0,
        reviewer="",
        grace_days=0,
        bytes_scanned=0,
        accuracy=0.0,
        status=VariantRequestStatus.PROPOSED,
    )


class VariantRequestRule(Protocol):
    """A rule a variant request must pass. Check returns its problems, or none."""

    def check(self, item: VariantRequest) -> list[str]: ...


@dataclass
class VariantRequestRequiredCodeRule:
    message: str

    def check(self, item: VariantRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantRequestAllowedNameRule:
    allowed: list[str]

    def check(self, item: VariantRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class VariantRequestRequiredNameRule:
    message: str

    def check(self, item: VariantRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantRequestValidator:
    """Runs every rule of a variant request."""

    rules: list[VariantRequestRule]

    def validate(self, item: VariantRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_request_validator() -> VariantRequestValidator:
    return VariantRequestValidator(
        rules=[VariantRequestRequiredCodeRule(message="variant request needs an entry"), VariantRequestAllowedNameRule(allowed=[]), VariantRequestRequiredNameRule(message="variant request needs this field")],
    )


@dataclass
class VariantRequestReport:
    """Totals of variant requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_variant_request_report(title: str, items: list[VariantRequest], clock: Clock) -> VariantRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return VariantRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_variant_request_code(code: str) -> str:
    """Puts a variant request code in its canonical VR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VR-"):
        return clean
    return f"VR-{clean.replace(' ', '-')}"


def variant_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
