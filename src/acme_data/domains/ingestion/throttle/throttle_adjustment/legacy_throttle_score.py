"""Legacy throttle scores: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.ingestion.throttle.proposal.pending_throttle_proposal import PendingThrottleProposal
from acme_data.domains.ingestion.throttle.proposal.throttle_estimate import normalize_throttle_estimate_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyThrottleScoreStatus(StrEnum):
    """Where a legacy throttle score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyThrottleScore:
    """The record of a legacy throttle score and its current status."""

    code: str
    name: str
    maximum: float
    window_days: int
    currency: str
    status: LegacyThrottleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleScoreStatus) -> bool:
        match self.status:
            case LegacyThrottleScoreStatus.DRAFT:
                match next_:
                    case LegacyThrottleScoreStatus.SUSPENDED:
                        return True
                return False
            case LegacyThrottleScoreStatus.PENDING:
                return next_ == LegacyThrottleScoreStatus.ACTIVE or next_ == LegacyThrottleScoreStatus.CLOSED
            case LegacyThrottleScoreStatus.ACTIVE:
                match next_:
                    case LegacyThrottleScoreStatus.SUSPENDED | LegacyThrottleScoreStatus.CLOSED:
                        return True
                return False
            case LegacyThrottleScoreStatus.SUSPENDED:
                return next_ == LegacyThrottleScoreStatus.CLOSED
        return False

    def move_to(self, next_: LegacyThrottleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.maximum + float(self.window_days), 2)

    def copy(self) -> LegacyThrottleScore:
        return LegacyThrottleScore(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            window_days=self.window_days,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_throttle_score(code: str, name: str) -> LegacyThrottleScore:
    """Starts a legacy throttle score in status draft."""
    return LegacyThrottleScore(
        code=code,
        name=name,
        maximum=0.0,
        window_days=0,
        currency="",
        status=LegacyThrottleScoreStatus.DRAFT,
    )


@dataclass
class LegacyThrottleScoreReport:
    """Totals of legacy throttle scores by name."""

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


def build_legacy_throttle_score_report(
    title: str,
    items: list[LegacyThrottleScore],
    clock: Clock,
) -> LegacyThrottleScoreReport:
    groups: dict[str, list[LegacyThrottleScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyThrottleScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return LegacyThrottleScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_throttle_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_legacy_throttle_score(score: float) -> str:
    """Names the band a legacy throttle score score falls in."""
    if score < 28.2:
        return "critical"
    if score < 34.1:
        return "elevated"
    return "ok"


def probe_legacy_throttle_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-throttle-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_throttle_proposals_for_score(items: list[PendingThrottleProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_throttle_scores_from_proposal(items: list[PendingThrottleProposal]) -> list[LegacyThrottleScore]:
    out: list[LegacyThrottleScore] = []
    for item in items:
        derived = new_legacy_throttle_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_legacy_throttle_score(item: LegacyThrottleScore) -> str:
    return normalize_throttle_estimate_code(item.code)
