"""Tiered expectation rollups: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.quality.expectation.agreement.fallback_expectation_proposal import (
    FallbackExpectationProposal,
    normalize_fallback_expectation_proposal_code,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredExpectationRollupStatus(StrEnum):
    """Where a tiered expectation rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredExpectationRollup:
    """A tiered expectation rollup. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    threshold: float
    category: str
    batch_size: int
    contact_email: str
    attributes: dict[str, str]
    freshness_hours: int
    attempts: int
    status: TieredExpectationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationRollupStatus) -> bool:
        match self.status:
            case TieredExpectationRollupStatus.PROPOSED:
                match next_:
                    case TieredExpectationRollupStatus.APPROVED | TieredExpectationRollupStatus.WITHDRAWN:
                        return True
                return False
            case TieredExpectationRollupStatus.APPROVED:
                return next_ == TieredExpectationRollupStatus.REJECTED
            case TieredExpectationRollupStatus.REJECTED:
                return next_ == TieredExpectationRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredExpectationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.threshold + float(self.batch_size), 2)

    def copy(self) -> TieredExpectationRollup:
        return TieredExpectationRollup(
            code=self.code,
            label=self.label,
            phone=self.phone,
            threshold=self.threshold,
            category=self.category,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            attributes=self.attributes,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_expectation_rollup(code: str, label: str) -> TieredExpectationRollup:
    """Starts a tiered expectation rollup in status proposed."""
    return TieredExpectationRollup(
        code=code,
        label=label,
        phone="",
        threshold=0.0,
        category="",
        batch_size=0,
        contact_email="",
        attributes={},
        freshness_hours=0,
        attempts=0,
        status=TieredExpectationRollupStatus.PROPOSED,
    )


@dataclass
class TieredExpectationRollupView:
    """How screens and exports show a tiered expectation rollup."""

    code: str
    label_text: str
    phone_text: str
    threshold: str
    category_text: str
    batch_size_text: str
    contact_email: str
    freshness_hours_text: str
    attempts: str
    status_label: str


def to_tiered_expectation_rollup_view(item: TieredExpectationRollup) -> TieredExpectationRollupView:
    return TieredExpectationRollupView(
        code=truncate(item.code, 40),
        label_text=item.label,
        phone_text=truncate(item.phone, 64),
        threshold=format(item.threshold, ".2f"),
        category_text=item.category,
        batch_size_text=str(item.batch_size),
        contact_email=item.contact_email,
        freshness_hours_text=str(item.freshness_hours),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_expectation_rollup_views(items: list[TieredExpectationRollup]) -> list[TieredExpectationRollupView]:
    views: list[TieredExpectationRollupView] = []
    for item in items:
        views.append(to_tiered_expectation_rollup_view(item))
    return views


def sum_tiered_expectation_rollup_view(view: TieredExpectationRollupView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_batch_size = int(view.batch_size_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_threshold + float(parsed_batch_size) + float(parsed_freshness_hours)


def probe_tiered_expectation_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-expectation-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_expectation_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_fallback_expectation_proposals_for_rollup(
    items: list[FallbackExpectationProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_tiered_expectation_rollups_from_proposal(
    items: list[FallbackExpectationProposal],
) -> list[TieredExpectationRollup]:
    out: list[TieredExpectationRollup] = []
    for item in items:
        derived = new_tiered_expectation_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_tiered_expectation_rollup(item: TieredExpectationRollup) -> str:
    return normalize_fallback_expectation_proposal_code(item.code)
