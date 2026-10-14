"""Strict replay cycles: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.streaming.topic.global_topic_metric.legacy_topic_metric import LegacyTopicMetric
from acme_data.domains.streaming.topic.global_topic_metric.topic_request import classify_topic_request
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictReplayCycleStatus(StrEnum):
    """Where a strict replay cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictReplayCycle:
    """A strict replay cycle. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    quantity: int
    schema_version: int
    rate: float
    sample_rate: float
    country: str
    score: float
    source: str
    status: StrictReplayCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictReplayCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictReplayCycleStatus) -> bool:
        match self.status:
            case StrictReplayCycleStatus.IDLE:
                match next_:
                    case StrictReplayCycleStatus.WARMING | StrictReplayCycleStatus.STOPPED:
                        return True
                return False
            case StrictReplayCycleStatus.WARMING:
                return next_ == StrictReplayCycleStatus.READY or next_ == StrictReplayCycleStatus.STOPPED
            case StrictReplayCycleStatus.READY:
                match next_:
                    case StrictReplayCycleStatus.DRAINING | StrictReplayCycleStatus.STOPPED:
                        return True
                return False
            case StrictReplayCycleStatus.DRAINING:
                return next_ == StrictReplayCycleStatus.STOPPED
        return False

    def move_to(self, next_: StrictReplayCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict replay cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'strict replay cycle'} {self.code}"

    def effective_load(self) -> float:
        return round(self.rate - self.score, 2)

    def copy(self) -> StrictReplayCycle:
        return StrictReplayCycle(
            code=self.code,
            name=self.name,
            cost=self.cost,
            quantity=self.quantity,
            schema_version=self.schema_version,
            rate=self.rate,
            sample_rate=self.sample_rate,
            country=self.country,
            score=self.score,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_replay_cycle(code: str, name: str) -> StrictReplayCycle:
    """Starts a strict replay cycle in status idle."""
    return StrictReplayCycle(
        code=code,
        name=name,
        cost=0.0,
        quantity=0,
        schema_version=0,
        rate=0.0,
        sample_rate=0.0,
        country="",
        score=0.0,
        source="",
        status=StrictReplayCycleStatus.IDLE,
    )


@dataclass
class StrictReplayCycleReport:
    """Totals of strict replay cycles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_strict_replay_cycle_report(
    title: str,
    items: list[StrictReplayCycle],
    clock: Clock,
) -> StrictReplayCycleReport:
    groups: dict[str, list[StrictReplayCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictReplayCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return StrictReplayCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_strict_replay_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_replay_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_replay_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def strict_replay_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73444.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73444.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_topic_metrics_for_cycle(items: list[LegacyTopicMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_strict_replay_cycles_from_metric(items: list[LegacyTopicMetric]) -> list[StrictReplayCycle]:
    out: list[StrictReplayCycle] = []
    for item in items:
        derived = new_strict_replay_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_strict_replay_cycle(item: StrictReplayCycle) -> str:
    return classify_topic_request(item.effective_load())
