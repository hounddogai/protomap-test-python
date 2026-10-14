"""Primary classification quotas: the record, its calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.default_domain_checkpoint.domain_claim import normalize_domain_claim_code
from acme_data.domains.catalogops.domain.default_domain_checkpoint.strict_domain_checkpoint import (
    StrictDomainCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryClassificationQuotaStatus(StrEnum):
    """Where a primary classification quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryClassificationQuota:
    """The record of a primary classification quota and its current status."""

    code: str
    label: str
    channel: str
    category: str
    revision: int
    attempts: int
    name: str
    status: PrimaryClassificationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryClassificationQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryClassificationQuotaStatus) -> bool:
        match self.status:
            case PrimaryClassificationQuotaStatus.OPEN:
                match next_:
                    case PrimaryClassificationQuotaStatus.RESOLVED:
                        return True
                return False
            case PrimaryClassificationQuotaStatus.IN_REVIEW:
                return next_ == PrimaryClassificationQuotaStatus.RESOLVED or next_ == PrimaryClassificationQuotaStatus.REOPENED
            case PrimaryClassificationQuotaStatus.RESOLVED:
                match next_:
                    case PrimaryClassificationQuotaStatus.REOPENED | PrimaryClassificationQuotaStatus.ARCHIVED:
                        return True
                return False
            case PrimaryClassificationQuotaStatus.REOPENED:
                return next_ == PrimaryClassificationQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryClassificationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary classification quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'primary classification quota'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.revision) - float(self.attempts), 2)

    def copy(self) -> PrimaryClassificationQuota:
        return PrimaryClassificationQuota(
            code=self.code,
            label=self.label,
            channel=self.channel,
            category=self.category,
            revision=self.revision,
            attempts=self.attempts,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_classification_quota(code: str, label: str) -> PrimaryClassificationQuota:
    """Starts a primary classification quota in status open."""
    return PrimaryClassificationQuota(
        code=code,
        label=label,
        channel="",
        category="",
        revision=0,
        attempts=0,
        name="",
        status=PrimaryClassificationQuotaStatus.OPEN,
    )


class PrimaryClassificationQuotaFactor(Protocol):
    """One step of the primary classification quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryClassificationQuota, value: float) -> float: ...


@dataclass
class RoundingPrimaryClassificationQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryClassificationQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPrimaryClassificationQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryClassificationQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelPrimaryClassificationQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PrimaryClassificationQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryClassificationQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryClassificationQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryClassificationQuotaAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: PrimaryClassificationQuota, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PrimaryClassificationQuotaEngine:
    """Runs the primary classification quota steps in order and keeps a trace of each."""

    steps: list[PrimaryClassificationQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryClassificationQuota) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryClassificationQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_classification_quota_engine(flags: Registry) -> PrimaryClassificationQuotaEngine:
    return PrimaryClassificationQuotaEngine(
        steps=[RoundingPrimaryClassificationQuotaAdjuster(step=0.5), PercentPrimaryClassificationQuotaAdjuster(percent=-21.9), ChannelPrimaryClassificationQuotaAdjuster(factors={"west": 0.72}), FlaggedPrimaryClassificationQuotaAdjuster(flags=flags, flag="primary-classification-quota-rolling", percent=4.8), PrimaryClassificationQuotaAttemptsOffsetAdjuster(weight=0.39)],
        trace=[],
        floor=2.2,
        ceiling=91643.1,
    )


@dataclass
class PrimaryClassificationQuotaReport:
    """Totals of primary classification quotas by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_primary_classification_quota_report(
    title: str,
    items: list[PrimaryClassificationQuota],
    clock: Clock,
) -> PrimaryClassificationQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryClassificationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_classification_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38225.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38225.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_classification_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-classification-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_classification_quota_code(code: str) -> str:
    """Puts a primary classification quota code in its canonical PCQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCQ-"):
        return clean
    return f"PCQ-{clean.replace(' ', '-')}"


def summarize_strict_domain_checkpoints_for_quota(items: list[StrictDomainCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_primary_classification_quotas_from_checkpoint(
    items: list[StrictDomainCheckpoint],
) -> list[PrimaryClassificationQuota]:
    out: list[PrimaryClassificationQuota] = []
    for item in items:
        derived = new_primary_classification_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_primary_classification_quota(item: PrimaryClassificationQuota) -> str:
    return normalize_domain_claim_code(item.code)
