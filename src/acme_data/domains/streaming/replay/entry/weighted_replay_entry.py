"""Weighted replay entries: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.digest.fallback_topic_claim import normalize_fallback_topic_claim_code
from acme_data.domains.streaming.topic.digest.global_topic_digest import GlobalTopicDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedReplayEntryStatus(StrEnum):
    """Where a weighted replay entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedReplayEntry:
    """A weighted replay entry. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    description: str
    region: str
    freshness_hours: int
    attempts: int
    revision: int
    status: WeightedReplayEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedReplayEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedReplayEntryStatus) -> bool:
        match self.status:
            case WeightedReplayEntryStatus.REQUESTED:
                match next_:
                    case WeightedReplayEntryStatus.GRANTED:
                        return True
                return False
            case WeightedReplayEntryStatus.GRANTED:
                return next_ == WeightedReplayEntryStatus.REVOKED or next_ == WeightedReplayEntryStatus.EXPIRED
            case WeightedReplayEntryStatus.REVOKED:
                match next_:
                    case WeightedReplayEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedReplayEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted replay entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) - float(self.revision), 2)

    def copy(self) -> WeightedReplayEntry:
        return WeightedReplayEntry(
            code=self.code,
            title=self.title,
            budget=self.budget,
            description=self.description,
            region=self.region,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_replay_entry(code: str, title: str) -> WeightedReplayEntry:
    """Starts a weighted replay entry in status requested."""
    return WeightedReplayEntry(
        code=code,
        title=title,
        budget=0.0,
        description="",
        region="",
        freshness_hours=0,
        attempts=0,
        revision=0,
        status=WeightedReplayEntryStatus.REQUESTED,
    )


class WeightedReplayEntryRule(Protocol):
    """A rule a weighted replay entry must pass. Check returns its problems, or none."""

    def check(self, item: WeightedReplayEntry) -> list[str]: ...


@dataclass
class WeightedReplayEntryRequiredRegionRule:
    message: str

    def check(self, item: WeightedReplayEntry) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedReplayEntryTitleLengthRule:
    max_length: int

    def check(self, item: WeightedReplayEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedReplayEntryRequiredTitleRule:
    message: str

    def check(self, item: WeightedReplayEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedReplayEntryValidator:
    """Runs every rule of a weighted replay entry."""

    rules: list[WeightedReplayEntryRule]

    def validate(self, item: WeightedReplayEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedReplayEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedReplayEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_replay_entry_validator() -> WeightedReplayEntryValidator:
    return WeightedReplayEntryValidator(
        rules=[WeightedReplayEntryRequiredRegionRule(message="weighted replay entry needs an entry"), WeightedReplayEntryTitleLengthRule(max_length=64), WeightedReplayEntryRequiredTitleRule(message="weighted replay entry needs a value")],
    )


class WeightedReplayEntryAdjuster(Protocol):
    """One step of the weighted replay entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedReplayEntry, value: float) -> float: ...


@dataclass
class CapWeightedReplayEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedReplayEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedReplayEntryFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: WeightedReplayEntry, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RoundingWeightedReplayEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedReplayEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedReplayEntryEngine:
    """Runs the weighted replay entry steps in order and keeps a trace of each."""

    steps: list[WeightedReplayEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedReplayEntry) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[WeightedReplayEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_replay_entry_engine() -> WeightedReplayEntryEngine:
    return WeightedReplayEntryEngine(
        steps=[CapWeightedReplayEntryAdjuster(cap=25652.0), WeightedReplayEntryFreshnessHoursOffsetAdjuster(weight=1.25), RoundingWeightedReplayEntryAdjuster(step=0.05)],
        trace=[],
        floor=4.4,
        ceiling=73650.0,
    )


@dataclass
class WeightedReplayEntryReport:
    """Totals of weighted replay entries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_weighted_replay_entry_report(
    title: str,
    items: list[WeightedReplayEntry],
    clock: Clock,
) -> WeightedReplayEntryReport:
    groups: dict[str, list[WeightedReplayEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedReplayEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return WeightedReplayEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_replay_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_replay_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_topic_digests_for_entry(items: list[GlobalTopicDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_replay_entries_from_digest(items: list[GlobalTopicDigest]) -> list[WeightedReplayEntry]:
    out: list[WeightedReplayEntry] = []
    for item in items:
        derived = new_weighted_replay_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_weighted_replay_entry(item: WeightedReplayEntry) -> str:
    return normalize_fallback_topic_claim_code(item.code)
