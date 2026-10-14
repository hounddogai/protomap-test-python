"""Variant claims: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class VariantClaimStatus(StrEnum):
    """Where a variant claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class VariantClaim:
    """The record of a variant claim and its current status."""

    code: str
    name: str
    margin: float
    bytes_scanned: int
    channel: str
    window_days: int
    owner_id: str
    status: VariantClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: VariantClaimStatus) -> bool:
        match self.status:
            case VariantClaimStatus.PROPOSED:
                return next_ == VariantClaimStatus.APPROVED or next_ == VariantClaimStatus.REJECTED
            case VariantClaimStatus.APPROVED:
                return next_ == VariantClaimStatus.WITHDRAWN
            case VariantClaimStatus.REJECTED:
                return next_ == VariantClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: VariantClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) * self.margin, 2)

    def copy(self) -> VariantClaim:
        return VariantClaim(
            code=self.code,
            name=self.name,
            margin=self.margin,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            window_days=self.window_days,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_claim(code: str, name: str) -> VariantClaim:
    """Starts a variant claim in status proposed."""
    return VariantClaim(
        code=code,
        name=name,
        margin=0.0,
        bytes_scanned=0,
        channel="",
        window_days=0,
        owner_id="",
        status=VariantClaimStatus.PROPOSED,
    )


class VariantClaimRule(Protocol):
    """A rule a variant claim must pass. Check returns its problems, or none."""

    def check(self, item: VariantClaim) -> list[str]: ...


@dataclass
class VariantClaimCodeLengthRule:
    max_length: int

    def check(self, item: VariantClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantClaimChannelLengthRule:
    max_length: int

    def check(self, item: VariantClaim) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantClaimMarginRangeRule:
    min: float
    max: float

    def check(self, item: VariantClaim) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class VariantClaimRequiredOwnerIdRule:
    message: str

    def check(self, item: VariantClaim) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantClaimRequiredCodeRule:
    message: str

    def check(self, item: VariantClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantClaimValidator:
    """Runs every rule of a variant claim."""

    rules: list[VariantClaimRule]

    def validate(self, item: VariantClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_claim_validator() -> VariantClaimValidator:
    return VariantClaimValidator(
        rules=[VariantClaimCodeLengthRule(max_length=120), VariantClaimChannelLengthRule(max_length=120), VariantClaimMarginRangeRule(min=7.9, max=1403.2), VariantClaimRequiredOwnerIdRule(message="variant claim needs this field"), VariantClaimRequiredCodeRule(message="variant claim needs this field")],
    )


def variant_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def variant_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60120.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60120.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_variant_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
