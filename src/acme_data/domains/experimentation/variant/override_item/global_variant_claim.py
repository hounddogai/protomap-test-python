"""Global variant claims: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalVariantClaimStatus(StrEnum):
    """Where a global variant claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalVariantClaim:
    """A global variant claim as the variant team keeps it."""

    code: str
    label: str
    expires_at: int
    drift: float
    sample_rate: float
    margin: float
    job_id: str
    region: str
    status: GlobalVariantClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalVariantClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalVariantClaimStatus) -> bool:
        match self.status:
            case GlobalVariantClaimStatus.PROPOSED:
                match next_:
                    case GlobalVariantClaimStatus.REJECTED:
                        return True
                return False
            case GlobalVariantClaimStatus.APPROVED:
                match next_:
                    case GlobalVariantClaimStatus.REJECTED | GlobalVariantClaimStatus.WITHDRAWN:
                        return True
                return False
            case GlobalVariantClaimStatus.REJECTED:
                return next_ == GlobalVariantClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalVariantClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global variant claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(self.sample_rate * self.margin, 2)

    def copy(self) -> GlobalVariantClaim:
        return GlobalVariantClaim(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            drift=self.drift,
            sample_rate=self.sample_rate,
            margin=self.margin,
            job_id=self.job_id,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_variant_claim(code: str, label: str) -> GlobalVariantClaim:
    """Starts a global variant claim in status proposed."""
    return GlobalVariantClaim(
        code=code,
        label=label,
        expires_at=0,
        drift=0.0,
        sample_rate=0.0,
        margin=0.0,
        job_id="",
        region="",
        status=GlobalVariantClaimStatus.PROPOSED,
    )


class GlobalVariantClaimRule(Protocol):
    """A rule a global variant claim must pass. Check returns its problems, or none."""

    def check(self, item: GlobalVariantClaim) -> list[str]: ...


@dataclass
class GlobalVariantClaimExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalVariantClaim) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalVariantClaimDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalVariantClaim) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlobalVariantClaimRequiredJobIdRule:
    message: str

    def check(self, item: GlobalVariantClaim) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalVariantClaimLabelLengthRule:
    max_length: int

    def check(self, item: GlobalVariantClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalVariantClaimRequiredCodeRule:
    message: str

    def check(self, item: GlobalVariantClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalVariantClaimValidator:
    """Runs every rule of a global variant claim."""

    rules: list[GlobalVariantClaimRule]

    def validate(self, item: GlobalVariantClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalVariantClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalVariantClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_variant_claim_validator() -> GlobalVariantClaimValidator:
    return GlobalVariantClaimValidator(
        rules=[GlobalVariantClaimExpiresAtRangeRule(min=16, max=120), GlobalVariantClaimDriftRangeRule(min=1.0, max=2084.1), GlobalVariantClaimRequiredJobIdRule(message="global variant claim needs this field"), GlobalVariantClaimLabelLengthRule(max_length=1000), GlobalVariantClaimRequiredCodeRule(message="global variant claim needs an entry")],
    )


@dataclass
class GlobalVariantClaimView:
    """How screens and exports show a global variant claim."""

    code: str
    label: str
    expires_at_text: str
    drift: str
    sample_rate: str
    margin: str
    job_id: str
    region: str
    status_label: str


def to_global_variant_claim_view(item: GlobalVariantClaim) -> GlobalVariantClaimView:
    return GlobalVariantClaimView(
        code=item.code,
        label=item.label,
        expires_at_text=str(item.expires_at),
        drift=format(item.drift, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        margin=format(item.margin, ".2f"),
        job_id=item.job_id,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_global_variant_claim_views(items: list[GlobalVariantClaim]) -> list[GlobalVariantClaimView]:
    views: list[GlobalVariantClaimView] = []
    for item in items:
        views.append(to_global_variant_claim_view(item))
    return views


def sum_global_variant_claim_view(view: GlobalVariantClaimView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_drift = float(view.drift)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_expires_at) + parsed_drift + parsed_sample_rate


def global_variant_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37748.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37748.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_variant_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_global_variant_claim(score: float) -> str:
    """Names the band a global variant claim score falls in."""
    if score < 3.9:
        return "critical"
    if score < 72.4:
        return "ok"
    if score < 82.2:
        return "low"
    return "minimal"
