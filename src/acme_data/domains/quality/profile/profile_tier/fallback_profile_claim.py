"""Fallback profile claims: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackProfileClaimStatus(StrEnum):
    """Where a fallback profile claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackProfileClaim:
    """One fallback profile claim, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    model_id: str
    bytes_scanned: int
    attempts: int
    locale: str
    status: FallbackProfileClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackProfileClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackProfileClaimStatus) -> bool:
        match self.status:
            case FallbackProfileClaimStatus.OPEN:
                return next_ == FallbackProfileClaimStatus.REOPENED
            case FallbackProfileClaimStatus.IN_REVIEW:
                match next_:
                    case FallbackProfileClaimStatus.RESOLVED | FallbackProfileClaimStatus.ARCHIVED:
                        return True
                return False
            case FallbackProfileClaimStatus.RESOLVED:
                return next_ == FallbackProfileClaimStatus.ARCHIVED
            case FallbackProfileClaimStatus.REOPENED:
                match next_:
                    case FallbackProfileClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackProfileClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback profile claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback profile claim'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) + float(self.bytes_scanned), 2)

    def copy(self) -> FallbackProfileClaim:
        return FallbackProfileClaim(
            code=self.code,
            title=self.title,
            partition=self.partition,
            model_id=self.model_id,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_profile_claim(code: str, title: str) -> FallbackProfileClaim:
    """Starts a fallback profile claim in status open."""
    return FallbackProfileClaim(
        code=code,
        title=title,
        partition="",
        model_id="",
        bytes_scanned=0,
        attempts=0,
        locale="",
        status=FallbackProfileClaimStatus.OPEN,
    )


class FallbackProfileClaimRule(Protocol):
    """A rule a fallback profile claim must pass. Check returns its problems, or none."""

    def check(self, item: FallbackProfileClaim) -> list[str]: ...


@dataclass
class FallbackProfileClaimRequiredCodeRule:
    message: str

    def check(self, item: FallbackProfileClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackProfileClaimCodeLengthRule:
    max_length: int

    def check(self, item: FallbackProfileClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackProfileClaimAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: FallbackProfileClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is duplicated"]
        return []


@dataclass
class FallbackProfileClaimAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: FallbackProfileClaim) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackProfileClaimRequiredTitleRule:
    message: str

    def check(self, item: FallbackProfileClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackProfileClaimValidator:
    """Runs every rule of a fallback profile claim."""

    rules: list[FallbackProfileClaimRule]

    def validate(self, item: FallbackProfileClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackProfileClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackProfileClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_profile_claim_validator() -> FallbackProfileClaimValidator:
    return FallbackProfileClaimValidator(
        rules=[FallbackProfileClaimRequiredCodeRule(message="fallback profile claim needs this field"), FallbackProfileClaimCodeLengthRule(max_length=80), FallbackProfileClaimAllowedModelIdRule(allowed=["legacy", "pending", "seasonal"]), FallbackProfileClaimAttemptsRangeRule(min=120, max=3600), FallbackProfileClaimRequiredTitleRule(message="fallback profile claim needs a value")],
    )


@dataclass
class FallbackProfileClaimReport:
    """Totals of fallback profile claims by locale."""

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


def build_fallback_profile_claim_report(
    title: str,
    items: list[FallbackProfileClaim],
    clock: Clock,
) -> FallbackProfileClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackProfileClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_profile_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_fallback_profile_claim_code(code: str) -> str:
    """Puts a fallback profile claim code in its canonical FPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FPC-"):
        return clean
    return f"FPC-{clean.replace(' ', '-')}"
