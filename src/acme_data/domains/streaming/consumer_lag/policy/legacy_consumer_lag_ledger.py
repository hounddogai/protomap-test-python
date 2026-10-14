"""Legacy consumer lag ledgers: the record, its policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.replay.replay_target.strict_replay_target import StrictReplayTarget
from acme_data.domains.streaming.replay.replay_target.tiered_replay_preference import (
    tiered_replay_preference_bucket,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyConsumerLagLedgerStatus(StrEnum):
    """Where a legacy consumer lag ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyConsumerLagLedger:
    """The record of a legacy consumer lag ledger and its current status."""

    code: str
    name: str
    description: str
    score: float
    country: str
    sequence: int
    status: LegacyConsumerLagLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsumerLagLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsumerLagLedgerStatus) -> bool:
        match self.status:
            case LegacyConsumerLagLedgerStatus.REQUESTED:
                match next_:
                    case LegacyConsumerLagLedgerStatus.GRANTED | LegacyConsumerLagLedgerStatus.EXPIRED:
                        return True
                return False
            case LegacyConsumerLagLedgerStatus.GRANTED:
                match next_:
                    case LegacyConsumerLagLedgerStatus.REVOKED | LegacyConsumerLagLedgerStatus.EXPIRED:
                        return True
                return False
            case LegacyConsumerLagLedgerStatus.REVOKED:
                match next_:
                    case LegacyConsumerLagLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsumerLagLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consumer lag ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy consumer lag ledger'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.score * float(self.sequence), 2)

    def copy(self) -> LegacyConsumerLagLedger:
        return LegacyConsumerLagLedger(
            code=self.code,
            name=self.name,
            description=self.description,
            score=self.score,
            country=self.country,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_consumer_lag_ledger(code: str, name: str) -> LegacyConsumerLagLedger:
    """Starts a legacy consumer lag ledger in status requested."""
    return LegacyConsumerLagLedger(
        code=code,
        name=name,
        description="",
        score=0.0,
        country="",
        sequence=0,
        status=LegacyConsumerLagLedgerStatus.REQUESTED,
    )


def legacy_consumer_lag_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def legacy_consumer_lag_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_consumer_lag_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-consumer-lag-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_consumer_lag_ledger(score: float) -> str:
    """Names the band a legacy consumer lag ledger score falls in."""
    if score < 24.3:
        return "medium"
    if score < 27.9:
        return "high"
    if score < 88.2:
        return "elevated"
    return "minimal"


def summarize_strict_replay_targets_for_ledger(items: list[StrictReplayTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_legacy_consumer_lag_ledgers_from_target(
    items: list[StrictReplayTarget],
) -> list[LegacyConsumerLagLedger]:
    out: list[LegacyConsumerLagLedger] = []
    for item in items:
        derived = new_legacy_consumer_lag_ledger(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_legacy_consumer_lag_ledger(item: LegacyConsumerLagLedger) -> str:
    return tiered_replay_preference_bucket(item.adjusted_exposure())
