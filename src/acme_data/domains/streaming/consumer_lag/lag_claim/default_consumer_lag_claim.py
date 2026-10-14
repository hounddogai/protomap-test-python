"""Default consumer lag claims: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.partition_plan.plan_profile.capped_partition_plan_ledger import (
    CappedPartitionPlanLedger,
)
from acme_data.domains.streaming.partition_plan.plan_profile.strict_partition_plan_threshold import (
    strict_partition_plan_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultConsumerLagClaimStatus(StrEnum):
    """Where a default consumer lag claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultConsumerLagClaim:
    """A default consumer lag claim. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    batch_size: int
    ceiling: float
    limit: int
    column: str
    bytes_scanned: int
    segment: str
    revision: int
    status: DefaultConsumerLagClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsumerLagClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsumerLagClaimStatus) -> bool:
        match self.status:
            case DefaultConsumerLagClaimStatus.DRAFT:
                return next_ == DefaultConsumerLagClaimStatus.ACTIVE
            case DefaultConsumerLagClaimStatus.PENDING:
                match next_:
                    case DefaultConsumerLagClaimStatus.SUSPENDED:
                        return True
                return False
            case DefaultConsumerLagClaimStatus.ACTIVE:
                return next_ == DefaultConsumerLagClaimStatus.SUSPENDED or next_ == DefaultConsumerLagClaimStatus.CLOSED
            case DefaultConsumerLagClaimStatus.SUSPENDED:
                return next_ == DefaultConsumerLagClaimStatus.CLOSED
        return False

    def move_to(self, next_: DefaultConsumerLagClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consumer lag claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(float(self.bytes_scanned) + self.ceiling, 2)

    def copy(self) -> DefaultConsumerLagClaim:
        return DefaultConsumerLagClaim(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            limit=self.limit,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_consumer_lag_claim(code: str, label: str) -> DefaultConsumerLagClaim:
    """Starts a default consumer lag claim in status draft."""
    return DefaultConsumerLagClaim(
        code=code,
        label=label,
        maximum=0.0,
        batch_size=0,
        ceiling=0.0,
        limit=0,
        column="",
        bytes_scanned=0,
        segment="",
        revision=0,
        status=DefaultConsumerLagClaimStatus.DRAFT,
    )


@dataclass
class DefaultConsumerLagClaimReport:
    """Totals of default consumer lag claims by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_default_consumer_lag_claim_report(
    title: str,
    items: list[DefaultConsumerLagClaim],
    clock: Clock,
) -> DefaultConsumerLagClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultConsumerLagClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_consumer_lag_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_consumer_lag_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_default_consumer_lag_claim_code(code: str) -> str:
    """Puts a default consumer lag claim code in its canonical DCLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCLC-"):
        return clean
    return f"DCLC-{clean.replace(' ', '-')}"


def probe_default_consumer_lag_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-consumer-lag-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_partition_plan_ledgers_for_claim(items: list[CappedPartitionPlanLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_default_consumer_lag_claims_from_ledger(
    items: list[CappedPartitionPlanLedger],
) -> list[DefaultConsumerLagClaim]:
    out: list[DefaultConsumerLagClaim] = []
    for item in items:
        derived = new_default_consumer_lag_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_default_consumer_lag_claim(item: DefaultConsumerLagClaim) -> float:
    return strict_partition_plan_threshold_weight(5, True)
