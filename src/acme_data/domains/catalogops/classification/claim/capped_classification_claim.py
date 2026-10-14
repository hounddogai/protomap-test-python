"""Capped classification claims: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.catalogops.domain.reservation.domain_reservation import DomainReservation
from acme_data.domains.catalogops.domain.reservation.domain_template import normalize_domain_template_code
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedClassificationClaimStatus(StrEnum):
    """Where a capped classification claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedClassificationClaim:
    """A capped classification claim as the classification team keeps it."""

    code: str
    title: str
    ceiling: float
    budget: float
    model_id: str
    label: str
    grace_days: int
    unit: str
    channel: str
    partition: str
    version: int
    status: CappedClassificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedClassificationClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedClassificationClaimStatus) -> bool:
        match self.status:
            case CappedClassificationClaimStatus.PROPOSED:
                match next_:
                    case CappedClassificationClaimStatus.APPROVED | CappedClassificationClaimStatus.WITHDRAWN:
                        return True
                return False
            case CappedClassificationClaimStatus.APPROVED:
                match next_:
                    case CappedClassificationClaimStatus.REJECTED | CappedClassificationClaimStatus.WITHDRAWN:
                        return True
                return False
            case CappedClassificationClaimStatus.REJECTED:
                return next_ == CappedClassificationClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedClassificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped classification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'capped classification claim'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.grace_days) + self.budget, 2)

    def copy(self) -> CappedClassificationClaim:
        return CappedClassificationClaim(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            budget=self.budget,
            model_id=self.model_id,
            label=self.label,
            grace_days=self.grace_days,
            unit=self.unit,
            channel=self.channel,
            partition=self.partition,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_classification_claim(code: str, title: str) -> CappedClassificationClaim:
    """Starts a capped classification claim in status proposed."""
    return CappedClassificationClaim(
        code=code,
        title=title,
        ceiling=0.0,
        budget=0.0,
        model_id="",
        label="",
        grace_days=0,
        unit="",
        channel="",
        partition="",
        version=0,
        status=CappedClassificationClaimStatus.PROPOSED,
    )


@dataclass
class CappedClassificationClaimView:
    """How screens and exports show a capped classification claim."""

    code_text: str
    title: str
    ceiling: str
    budget: str
    model_id: str
    label: str
    grace_days_text: str
    unit_text: str
    channel: str
    partition: str
    version_text: str
    status_label: str


def to_capped_classification_claim_view(item: CappedClassificationClaim) -> CappedClassificationClaimView:
    return CappedClassificationClaimView(
        code_text=truncate(item.code, 40),
        title=item.title,
        ceiling=format(item.ceiling, ".2f"),
        budget=format(item.budget, ".2f"),
        model_id=truncate(item.model_id, 64),
        label=truncate(item.label, 40),
        grace_days_text=str(item.grace_days),
        unit_text=truncate(item.unit, 120),
        channel=item.channel,
        partition=truncate(item.partition, 80),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_capped_classification_claim_views(
    items: list[CappedClassificationClaim],
) -> list[CappedClassificationClaimView]:
    views: list[CappedClassificationClaimView] = []
    for item in items:
        views.append(to_capped_classification_claim_view(item))
    return views


def sum_capped_classification_claim_view(view: CappedClassificationClaimView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_budget = float(view.budget)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_ceiling + parsed_budget + float(parsed_grace_days)


def capped_classification_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_classification_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_classification_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-classification-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_domain_reservations_for_claim(items: list[DomainReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_classification_claims_from_reservation(
    items: list[DomainReservation],
) -> list[CappedClassificationClaim]:
    out: list[CappedClassificationClaim] = []
    for item in items:
        derived = new_capped_classification_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_capped_classification_claim(item: CappedClassificationClaim) -> str:
    return normalize_domain_template_code(item.code)
